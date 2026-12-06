import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import {
  Activity,
  ArrowLeft,
  BarChart3,
  Coins,
  Cpu,
  Database,
  FileText,
  Gift,
  HeartPulse,
  Home,
  LayoutGrid,
  LogOut,
  Menu,
  RefreshCw,
  Search,
  ShieldAlert,
  Sliders,
  Star,
  ThumbsDown,
  ThumbsUp,
  Users,
  Wallet,
  X,
  Download,
  type LucideIcon,
} from 'lucide-react';
import type { AuthUser } from '../account-api.ts';
import type { ThemeMode } from '../types.ts';
import { BrandLogo } from '../components/BrandMark.tsx';
import { ThemeSwitcher } from '../components/ThemeSwitcher.tsx';
import { LanguageSelector, useI18n } from '../i18n.tsx';
import { getAdminStrings } from './admin-i18n.ts';
import {
  AdminApiError,
  downloadAdminCsv,
  fetchAdminFeedback,
  fetchAdminOverview,
  fetchAdminRequests,
  fetchAdminUsers,
  updateAdminUserStatus,
  type AdminFeedbackResponse,
  type AdminOverviewResponse,
  type AdminRequestLog,
  type AdminUserSummary,
} from './admin-api.ts';
import { formatCompactNumber, formatCurrencyDisplay, type CurrencyView } from './AdminCharts.tsx';
import { AdminUserDrawer, useDialogFocusTrap } from './AdminUserDrawer.tsx';
import { AdminCreditsPanel, type AdminCreditsSection } from './AdminCreditsPanel.tsx';
import { AdminInsights } from './AdminInsights.tsx';
import { AdminReviewsPanel } from './AdminReviewsPanel.tsx';
import './admin.css';

export type AdminTab =
  | 'overview'
  | 'users'
  | 'runs'
  | 'feedback'
  | 'reviews'
  | 'analytics'
  | 'credits'
  | 'gift-codes'
  | 'plans'
  | 'health'
  | 'cache'
  | 'logs'
  | 'records'
  | 'exports';

type RangeOption = 'today' | '7d' | '30d' | '90d' | 'all' | 'custom';

interface AdminDashboardProps {
  user: AuthUser;
  token: string;
  theme: ThemeMode;
  onSelectTheme: (theme: ThemeMode) => void;
  onExitAdmin: () => void;
  onOpenHome?: () => void;
  onLogout: () => void;
}

const NAV_GROUPS: Array<{
  heading: 'Workspace' | 'Finance' | 'System' | 'Reporting';
  items: Array<{ id: AdminTab; label: string; icon: LucideIcon }>;
}> = [
  {
    heading: 'Workspace',
    items: [
      { id: 'overview', label: 'Overview', icon: LayoutGrid },
      { id: 'users', label: 'Users', icon: Users },
      { id: 'runs', label: 'Agent Runs', icon: Cpu },
      { id: 'feedback', label: 'Answer Feedback', icon: ThumbsUp },
      { id: 'reviews', label: 'User Reviews', icon: Star },
      { id: 'analytics', label: 'Analytics', icon: BarChart3 },
    ],
  },
  {
    heading: 'Finance',
    items: [
      { id: 'credits', label: 'Credits & Billing', icon: Wallet },
      { id: 'gift-codes', label: 'Gift Codes', icon: Gift },
      { id: 'plans', label: 'Plans', icon: Coins },
    ],
  },
  {
    heading: 'System',
    items: [
      { id: 'health', label: 'System Health', icon: HeartPulse },
      { id: 'cache', label: 'Cache & Storage', icon: Database },
      { id: 'logs', label: 'Logs', icon: FileText },
    ],
  },
  { heading: 'Reporting', items: [
    {id:'records',label:'Milestones & Records',icon:Activity},
    {id:'exports',label:'Export Reports',icon:Download},
  ]},
];

const TAB_META: Record<AdminTab, { title: string; subtitle: string; showRange?: boolean; showCurrency?: boolean }> = {
  records: {title:'Milestones & Records',subtitle:'Persistent historical aggregates and dated achievements, with completeness evidence.',showCurrency:true},
  exports: {title:'Export Reports',subtitle:'Period reports, chart images and portfolio evidence with shared metric definitions.',showRange:true,showCurrency:true},
  overview: {
    title: 'Overview',
    subtitle: 'People, research activity, and the usage behind it.',
    showRange: true,
    showCurrency: true,
  },
  users: {
    title: 'Users',
    subtitle: 'Registered accounts, RBAC roles, active sessions, and per-user quota caps.',
    showCurrency: true,
  },
  runs: {
    title: 'Agent Runs',
    subtitle: 'AI request ledger, latency, token usage, telemetry confidence, and error diagnostics.',
    showRange: true,
    showCurrency: true,
  },
  feedback: {
    title: 'Answer Feedback',
    showRange: true,
    subtitle: 'Collected user Like / Dislike votes on agent responses with paper and question context.',
  },
  reviews: {
    title: 'User Reviews',
    subtitle: 'Overall 1–5 star ratings and written user feedback (one review per user).',
  },
  analytics: {
    title: 'Analytics',
    subtitle: 'Explore research patterns, engagement, and operating costs.',
    showRange: true,
    showCurrency: true,
  },
  credits: {
    title: 'Credits & Billing',
    subtitle: 'Lifetime platform ledger distinguishing cash revenue, service charges, and API costs.',
    showCurrency: true,
  },
  'gift-codes': {
    title: 'Gift Codes',
    subtitle: 'Promotional & welcome campaigns, redemption progress, audience filters, and cost caps.',
    showCurrency: true,
  },
  plans: {
    title: 'Plans',
    subtitle: 'Free, Research Pro, and Research Max tiers, manual grants, model tariffs, and budgets.',
    showCurrency: true,
  },
  health: {
    title: 'System Health',
    subtitle: 'Single-process runtime health, RAM/DB footprint, active agent runs, and SSE limits.',
  },
  cache: {
    title: 'Cache & Storage',
    subtitle: 'Memory and persistent SSD artifact caches, hit rates, retention TTL, and size budgets.',
  },
  logs: {
    title: 'Logs',
    subtitle: 'Runtime error logs, immutable administrator audit trail, and compliance CSV exports.',
  },
};

function userInitials(fullName?: string, username?: string, email?: string): string {
  const source = (fullName || username || email || 'U').trim();
  const parts = source.split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return source.slice(0, 2).toUpperCase();
}

export const AdminDashboard: React.FC<AdminDashboardProps> = ({
  user,
  token,
  theme,
  onSelectTheme,
  onExitAdmin,
  onOpenHome,
  onLogout,
}) => {
  const { locale } = useI18n();
  const adm = getAdminStrings(locale);
  const [tab, setTab] = useState<AdminTab>('overview');
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const mobileCloseRef = useRef<HTMLButtonElement>(null);
  const mobileNavTitleId = useId();
  useDialogFocusTrap(mobileNavOpen, () => setMobileNavOpen(false), mobileCloseRef);

  const [reportTimezone, setReportTimezone] = useState('Asia/Ho_Chi_Minh');
  const [reportRevision, setReportRevision] = useState(0);
  const [range, setRange] = useState<RangeOption>('30d');
  const [customFrom, setCustomFrom] = useState('');
  const [customTo, setCustomTo] = useState('');
  const [appliedCustom,setAppliedCustom] = useState({from:'',to:''});
  const [currency, setCurrency] = useState<CurrencyView>('both');
  const scope = 'all' as const;
  const operation = 'all';
  const ownerId = '';

  const overviewRequest = useRef<AbortController | null>(null);
  const usersRequest = useRef<AbortController | null>(null);
  const ledgerRequest = useRef<AbortController | null>(null);

  const [overview, setOverview] = useState<AdminOverviewResponse | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [overviewStaleAt, setOverviewStaleAt] = useState<string | null>(null);

  // Users tab state
  const [usersData, setUsersData] = useState<{ items: AdminUserSummary[]; total: number }>({
    items: [],
    total: 0,
  });
  const [usersLoading, setUsersLoading] = useState(false);
  const [userSearch, setUserSearch] = useState('');
  const [userRoleFilter, setUserRoleFilter] = useState('all');
  const [userStatusFilter, setUserStatusFilter] = useState('all');
  const [userVerifiedFilter, setUserVerifiedFilter] = useState('all');
  const [userMethodFilter, setUserMethodFilter] = useState('all');
  const [userSort, setUserSort] = useState('created_desc');
  const [userPage, setUserPage] = useState(1);
  const [selectedUserId, setSelectedUserId] = useState<string | null>(null);

  // Requests tab state
  const [reqData, setReqData] = useState<{ items: AdminRequestLog[]; total: number }>({
    items: [],
    total: 0,
  });
  const [reqLoading, setReqLoading] = useState(false);
  const [reqSearch, setReqSearch] = useState('');
  const [reqModelFilter, setReqModelFilter] = useState('all');
  const [reqStatusFilter, setReqStatusFilter] = useState('all');
  const [reqPage, setReqPage] = useState(1);
  const [actionError, setActionError] = useState<string | null>(null);

  // Answer feedback tab state
  const feedbackRequest = useRef<AbortController | null>(null);
  const [fbData, setFbData] = useState<AdminFeedbackResponse | null>(null);
  const [fbLoading, setFbLoading] = useState(false);
  const [fbVoteFilter, setFbVoteFilter] = useState<'all' | 'like' | 'dislike'>('all');
  const [fbSearch, setFbSearch] = useState('');
  const [fbPage, setFbPage] = useState(0);

  const loadOverview = useCallback(async () => {
    overviewRequest.current?.abort();
    const controller = new AbortController();
    overviewRequest.current = controller;
    setOverviewLoading(true);
    setOverviewError(null);
    try {
      const data = await fetchAdminOverview(
          token,
          {
            range,
            scope,
            model: reqModelFilter,
            operation,
            owner_id: ownerId.trim(),
            ...(range === 'custom' && appliedCustom.from ? { date_from: appliedCustom.from } : {}),
            ...(range === 'custom' && appliedCustom.to ? { date_to: appliedCustom.to } : {}),
          },
          controller.signal,
        );
      if (!controller.signal.aborted) {
        setOverview(data);
        setOverviewStaleAt(null);
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setOverviewError(err instanceof AdminApiError ? err.detail : 'Unable to load admin analytics.');
        setOverviewStaleAt((prev) => prev ?? new Date().toISOString().slice(11, 19) + ' UTC');
      }
    } finally {
      if (!controller.signal.aborted) setOverviewLoading(false);
    }
  }, [token, range, appliedCustom, scope, reqModelFilter, operation, ownerId]);

  const loadUsers = useCallback(async () => {
    usersRequest.current?.abort();
    const controller = new AbortController();
    usersRequest.current = controller;
    setUsersLoading(true);
    setActionError(null);
    try {
      const res = await fetchAdminUsers(
        token,
        {
          q: userSearch,
          role: userRoleFilter,
          status: userStatusFilter,
          verified: userVerifiedFilter,
          method: userMethodFilter,
          sort: userSort,
          page: userPage,
          page_size: 20,
        },
        controller.signal,
      );
      if (!controller.signal.aborted) setUsersData({ items: res.items, total: res.total });
    } catch (err) {
      if (!controller.signal.aborted) {
        setActionError(err instanceof AdminApiError ? err.detail : 'Unable to load user directory.');
      }
    } finally {
      if (!controller.signal.aborted) setUsersLoading(false);
    }
  }, [token, userSearch, userRoleFilter, userStatusFilter, userVerifiedFilter, userMethodFilter, userSort, userPage]);

  const loadRequests = useCallback(async () => {
    ledgerRequest.current?.abort();
    const controller = new AbortController();
    ledgerRequest.current = controller;
    setReqLoading(true);
    setActionError(null);
    try {
      const res = await fetchAdminRequests(
        token,
        {
          scope,
          operation,
          owner_id: ownerId.trim(),
          q: reqSearch,
          model: reqModelFilter,
          status: reqStatusFilter,
          date_from: overview?.period.date_from,
          date_to: overview?.period.date_to,
          page: reqPage,
          page_size: 25,
        },
        controller.signal,
      );
      if (!controller.signal.aborted) setReqData({ items: res.items, total: res.total });
    } catch (err) {
      if (!controller.signal.aborted) {
        setActionError(err instanceof AdminApiError ? err.detail : 'Unable to load AI request ledger.');
      }
    } finally {
      if (!controller.signal.aborted) setReqLoading(false);
    }
  }, [
    token,
    reqSearch,
    reqModelFilter,
    reqStatusFilter,
    reqPage,
    overview?.period.date_from,
    overview?.period.date_to,
    scope,
    operation,
    ownerId,
  ]);

  const loadFeedback = useCallback(async () => {
    feedbackRequest.current?.abort();
    const controller = new AbortController();
    feedbackRequest.current = controller;
    setFbLoading(true);
    try {
      const res = await fetchAdminFeedback(
        token,
        { vote: fbVoteFilter, q: fbSearch, answer_only:'true', limit: 50, offset: fbPage * 50, range, timezone: reportTimezone, ...(range === 'custom' ? {date_from:appliedCustom.from,date_to:appliedCustom.to} : {}) },
        controller.signal,
      );
      if (!controller.signal.aborted) setFbData(res);
    } catch (err) {
      if (!controller.signal.aborted) {
        setActionError(err instanceof AdminApiError ? err.detail : 'Unable to load feedback records.');
      }
    } finally {
      if (!controller.signal.aborted) setFbLoading(false);
    }
  }, [token, fbVoteFilter, fbSearch, fbPage, range, appliedCustom, reportTimezone]);

  useEffect(() => {setFbPage(0);}, [range, appliedCustom, reportTimezone]);
  useEffect(()=>{
    if(tab!=='feedback')return;
    const refresh=()=>{if(!document.hidden)void loadFeedback();};
    const interval=window.setInterval(refresh,30_000);
    window.addEventListener('focus',refresh);
    return ()=>{window.clearInterval(interval);window.removeEventListener('focus',refresh);};
  },[tab,loadFeedback]);


  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    if (tab === 'users') {
      void loadUsers();
    } else if (tab === 'runs' && !overviewLoading) {
      void loadRequests();
    } else if (tab === 'feedback') {
      void loadFeedback();
    }
  }, [tab, loadUsers, loadRequests, loadFeedback, overviewLoading]);

  useEffect(
    () => () => {
      overviewRequest.current?.abort();
      usersRequest.current?.abort();
      ledgerRequest.current?.abort();
      feedbackRequest.current?.abort();
    },
    [],
  );

  const handleQuickSuspend = async (target: AdminUserSummary) => {
    setActionError(null);
    try {
      await updateAdminUserStatus(token, target.account_id, {
        is_active: !target.is_active,
        reason: target.is_active ? 'Suspended from admin directory' : 'Reactivated from admin directory',
      });
      await Promise.all([loadUsers(), loadOverview()]);
    } catch (err) {
      setActionError(err instanceof AdminApiError ? err.detail : 'Unable to update user status.');
    }
  };

  const renderCost = (usd: number | null | undefined, vnd: number | null | undefined) => {
    const rate = overview?.cost.usd_to_vnd_rate ?? 25400;
    const { primary, secondary, title } = formatCurrencyDisplay(usd, vnd, currency, rate);
    return (
      <span title={title}>
        <span>{primary}</span>
        {secondary && <span className="admin-vnd-sub">{secondary}</span>}
      </span>
    );
  };

  const modelOptions = overview?.consumption.models ?? [];

  const exportRequests = async () => {
    setActionError(null);
    try {
      await downloadAdminCsv(token, 'requests', {
        scope,
        model: reqModelFilter,
        operation,
        owner_id: ownerId.trim(),
        q: tab === 'runs' || tab === 'analytics' ? reqSearch : undefined,
        status: tab === 'runs' || tab === 'analytics' ? reqStatusFilter : undefined,
        date_from: overview?.period.date_from,
        date_to: overview?.period.date_to,
      });
    } catch (err) {
      setActionError(err instanceof AdminApiError ? err.detail : 'Unable to export requests.');
    }
  };

  const exportUsers = async () => {
    setActionError(null);
    try {
      await downloadAdminCsv(token, 'users', {
        q: userSearch,
        role: userRoleFilter,
        status: userStatusFilter,
        verified: userVerifiedFilter,
        method: userMethodFilter,
      });
    } catch (err) {
      setActionError(err instanceof AdminApiError ? err.detail : 'Unable to export users.');
    }
  };

  const selectTab = (next: AdminTab) => {
    setTab(next);
    setMobileNavOpen(false);
  };

  const renderNavContent = () => (
    <nav className="admin-nav" aria-label="Admin sections">
      {NAV_GROUPS.map((group) => (
        <div key={group.heading} className="admin-nav-group">
          <p className="admin-nav-heading">{adm.navGroups[group.heading as keyof typeof adm.navGroups] ?? group.heading}</p>
          <div className="admin-nav-list">
            {group.items.map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`admin-nav-btn ${active ? 'is-active' : ''}`}
                  aria-current={active ? 'page' : undefined}
                  onClick={() => selectTab(item.id)}
                >
                  <Icon size={16} aria-hidden={true} />
                  <span>{adm.tabs[item.id as keyof typeof adm.tabs]?.label ?? item.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </nav>
  );

  const meta = TAB_META[tab];
  const localizedMeta = adm.tabs[tab as keyof typeof adm.tabs] ?? {...meta,label:meta.title};
  const isCreditPanelSection =
    tab === 'credits' ||
    tab === 'gift-codes' ||
    tab === 'plans' ||
    tab === 'health' ||
    tab === 'cache' ||
    tab === 'logs';

  return (
    <div className="admin-shell">
      <header className="admin-topbar">
        <div className="admin-topbar-inner">
          <div className="admin-topbar-left">
            <button
              type="button"
              className="icon-btn admin-mobile-menu-btn"
              aria-label="Open admin navigation"
              aria-expanded={mobileNavOpen}
              aria-controls="admin-mobile-nav"
              onClick={() => setMobileNavOpen(true)}
            >
              <Menu size={18} aria-hidden="true" />
            </button>

            <button
              type="button"
              className="brand-button"
              onClick={onExitAdmin}
              title="Return to Semagist Workspace"
            >
              <span className="brand-mark-wrap">
                <BrandLogo size={20} />
              </span>
              <span className="brand-copy">
                <span className="brand-name">Semagist</span>
                <span className="brand-edition">Admin</span>
              </span>
            </button>
          </div>

          <div className="admin-topbar-right">
            {onOpenHome && (
              <button
                type="button"
                className="btn btn-secondary btn-sm admin-topbar-nav-action"
                onClick={onOpenHome}
                title={adm.home}
              >
                <Home size={14} aria-hidden="true" />
                <span>{adm.home}</span>
              </button>
            )}
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onExitAdmin}
              title={adm.workspace}
            >
              <ArrowLeft size={14} aria-hidden="true" />
              <span>{adm.workspace}</span>
            </button>

            <div className="admin-actor-badge" title={`${user.email} (${user.role})`}>
              <span className="admin-pill is-accent">
                {user.role === 'super_admin' ? 'Super Admin' : 'Admin'}
              </span>
              <span className="admin-actor-email">{user.full_name || user.email}</span>
            </div>

            <LanguageSelector compact />
            <ThemeSwitcher theme={theme} onSelectTheme={onSelectTheme} compact />

            <button
              type="button"
              className="icon-btn"
              onClick={onLogout}
              aria-label={adm.signOut}
              title={adm.signOut}
            >
              <LogOut size={16} aria-hidden="true" />
            </button>
          </div>
        </div>
      </header>

      <div className="admin-workspace-frame">
        <aside className="admin-sidebar" aria-label="Admin sidebar navigation">
          {renderNavContent()}
          <div className="admin-sidebar-foot">
            <div className="admin-sidebar-actor">
              <span className="admin-pill is-accent">
                {user.role === 'super_admin' ? 'Super Admin' : 'Admin'}
              </span>
              <span className="admin-mono admin-sidebar-email" title={user.email}>
                {user.email}
              </span>
            </div>
            {overview && (
              <p className="admin-hint">
                Rate: 1 USD = {overview.cost.usd_to_vnd_rate.toLocaleString()} VND
              </p>
            )}
          </div>
        </aside>

        {mobileNavOpen && (
          <div
            className="admin-drawer-backdrop admin-mobile-nav-backdrop"
            onClick={(e) => {
              if (e.target === e.currentTarget) setMobileNavOpen(false);
            }}
          >
            <aside
              id="admin-mobile-nav"
              className="admin-mobile-nav-drawer"
              role="dialog"
              aria-modal="true"
              aria-labelledby={mobileNavTitleId}
              tabIndex={-1}
            >
              <div className="admin-drawer-head">
                <div>
                  <p className="admin-eyebrow">Semagist</p>
                  <h2 id={mobileNavTitleId} className="admin-drawer-title">Admin Navigation</h2>
                </div>
                <button
                  ref={mobileCloseRef}
                  type="button"
                  className="icon-btn"
                  aria-label="Close navigation menu"
                  onClick={() => setMobileNavOpen(false)}
                >
                  <X size={18} aria-hidden="true" />
                </button>
              </div>
              {renderNavContent()}
              <div className="admin-mobile-nav-links">
                {onOpenHome && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      setMobileNavOpen(false);
                      onOpenHome();
                    }}
                  >
                    <Home size={14} aria-hidden="true" />
                    <span>Home</span>
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => {
                    setMobileNavOpen(false);
                    onExitAdmin();
                  }}
                >
                  <ArrowLeft size={14} aria-hidden="true" />
                  <span>Workspace</span>
                </button>
              </div>
            </aside>
          </div>
        )}

        <main className="admin-main" aria-busy={overviewLoading}>
          <div className="admin-filter-strip">
            <div className="admin-page-heading">
              <div className="admin-mobile-section-pill">
                <span className="admin-pill">
                  {localizedMeta.label}
                </span>
              </div>
              <h1 className="admin-page-title">{localizedMeta.title}</h1>
              <p className="admin-page-sub">{['overview','analytics'].includes(tab) ? meta.subtitle : localizedMeta.subtitle}</p>
              {meta.showRange && overview && !['overview','analytics','feedback','exports'].includes(tab) && (
                <p className="admin-page-sub">
                  UTC: <span className="admin-mono">{overview.period.date_from}</span> →{' '}
                  <span className="admin-mono">{overview.period.date_to}</span> · {adm.rateLabel}{' '}
                  <span className="admin-mono">1 USD = {overview.cost.usd_to_vnd_rate.toLocaleString()} VND</span>
                </p>
              )}
            </div>

            {(meta.showCurrency || meta.showRange) && (
              <div className="admin-filter-controls">
                {meta.showCurrency && (
                  <div className="admin-seg" role="group" aria-label="Currency format">
                    {(['both', 'usd', 'vnd'] as const).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        className={`admin-seg-btn ${currency === mode ? 'is-active' : ''}`}
                        onClick={() => setCurrency(mode)}
                        aria-pressed={currency === mode}
                      >
                        {mode.toUpperCase()}
                      </button>
                    ))}
                  </div>
                )}

                {meta.showRange && (
                  <>
                    {['overview','analytics','feedback','exports'].includes(tab) && <label className="insight-timezone"><span className="sr-only">Report timezone</span><select aria-label="Report timezone" value={reportTimezone} onChange={e=>setReportTimezone(e.target.value)}>
                      <option value="Asia/Ho_Chi_Minh">Asia/Ho_Chi_Minh</option><option value="UTC">UTC</option><option value="America/New_York">America/New_York</option><option value="Europe/London">Europe/London</option><option value="Asia/Tokyo">Asia/Tokyo</option>
                    </select></label>}
                    <div className="admin-seg" role="group" aria-label="Date range">
                      {(['today', '7d', '30d', '90d', 'all', 'custom'] as const).map((r) => (
                        <button
                          key={r}
                          type="button"
                          className={`admin-seg-btn ${range === r ? 'is-active' : ''}`}
                          onClick={() => {
                            if(r==='custom') {
                              const to=appliedCustom.to||new Date().toLocaleDateString('en-CA',{timeZone:reportTimezone});
                              const start=new Date(`${to}T00:00:00Z`);start.setUTCDate(start.getUTCDate()-29);
                              const from=appliedCustom.from||start.toISOString().slice(0,10);
                              setCustomFrom(from);setCustomTo(to);setAppliedCustom({from,to});
                            }
                            setRange(r);
                            setReqPage(1);
                          }}
                          aria-pressed={range === r}
                        >
                          {r === 'custom' ? adm.custom : r === 'today' ? 'Today' : r === 'all' ? 'All Time' : r.toUpperCase()}
                        </button>
                      ))}
                    </div>

                    {range === 'custom' && (
                      <div className="admin-custom-dates">
                        <input
                          type="date"
                          aria-label="Start date"
                          value={customFrom}
                          onChange={(e) => {
                            setCustomFrom(e.target.value);
                            setReqPage(1);
                          }}
                        />
                        <span>to</span>
                        <input
                          type="date"
                          aria-label="End date"
                          value={customTo}
                          onChange={(e) => {
                            setCustomTo(e.target.value);
                            setReqPage(1);
                          }}
                        />
                        <button type="button" className="btn btn-secondary btn-sm"
                          disabled={!customFrom||!customTo||customFrom>customTo||(Date.parse(customTo)-Date.parse(customFrom))/86400000>366||customTo>new Date().toLocaleDateString('en-CA',{timeZone:reportTimezone})}
                          onClick={()=>{setAppliedCustom({from:customFrom,to:customTo});setReqPage(1);}}>Apply dates</button>
                        {(customFrom>customTo||(Date.parse(customTo)-Date.parse(customFrom))/86400000>366)&&<span className="insight-date-hint">Choose an ordered range up to 366 days.</span>}
                      </div>
                    )}

                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => {
                        setReportRevision(r => r + 1);
                        if (tab === 'feedback') void loadFeedback();
                        void loadOverview();
                        if (tab === 'runs' || tab === 'analytics') void loadRequests();
                      }}
                      disabled={overviewLoading}
                    >
                      <RefreshCw size={14} aria-hidden="true" />
                      <span>{overviewLoading ? adm.refreshing : adm.refresh}</span>
                    </button>
                  </>
                )}
              </div>
            )}
          </div>

          {overviewLoading && !overview && (
            <p role="status" className="admin-empty-chart">
              Loading admin analytics…
            </p>
          )}

          {(overviewError || actionError) && (
            <div className="admin-banner is-danger" role="alert">
              <ShieldAlert size={16} aria-hidden="true" />
              <div className="admin-banner-copy">
                <span>{overviewError || actionError}</span>
                {overview && overviewStaleAt && (
                  <span className="admin-hint">
                    Showing previously loaded snapshot (stale since {overviewStaleAt}).
                  </span>
                )}
              </div>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  void loadOverview();
                  if (tab === 'users') void loadUsers();
                  if (tab === 'runs' || tab === 'analytics') void loadRequests();
                }}
              >
                Retry
              </button>
            </div>
          )}

          {overview && overview.cost.alerts.length > 0 && (
            <div className="admin-alerts-stack">
              {overview.cost.alerts.map((alert, idx) => (
                <div
                  key={`${alert.scope}-${idx}`}
                  className={`admin-banner ${alert.severity === 'critical' ? 'is-danger' : 'is-warn'}`}
                  role="status"
                >
                  <ShieldAlert size={16} aria-hidden="true" />
                  <div className="admin-banner-copy">
                    <strong>{alert.title}:</strong> {alert.message}
                  </div>
                </div>
              ))}
            </div>
          )}

          {(['overview', 'analytics', 'records', 'exports', 'feedback'] as const).includes(tab as 'overview') && (
            <AdminInsights token={token} mode={tab as 'overview'|'analytics'|'records'|'exports'|'feedback'}
              range={range} dateFrom={appliedCustom.from} dateTo={appliedCustom.to} timezone={reportTimezone}
              currency={currency} revision={reportRevision} onUser={setSelectedUserId} onOpenUsers={()=>setTab('users')} />
          )}

          {tab === 'users' && (
            <div className="admin-panel-stack">
              <div className="admin-toolbar">
                <div className="admin-search-box">
                  <Search size={15} aria-hidden="true" />
                  <input
                    type="search"
                    aria-label="Search accounts"
                    placeholder={adm.users.searchPlaceholder}
                    value={userSearch}
                    onChange={(e) => {
                      setUserSearch(e.target.value);
                      setUserPage(1);
                    }}
                  />
                </div>

                <div className="admin-filter-group">
                  <select
                    aria-label="Filter role"
                    value={userRoleFilter}
                    onChange={(e) => {
                      setUserRoleFilter(e.target.value);
                      setUserPage(1);
                    }}
                  >
                    <option value="all">{adm.users.allRoles}</option>
                    <option value="user">User</option>
                    <option value="admin">Admin</option>
                    <option value="super_admin">Super Admin</option>
                  </select>
                  <select
                    aria-label="Filter status"
                    value={userStatusFilter}
                    onChange={(e) => {
                      setUserStatusFilter(e.target.value);
                      setUserPage(1);
                    }}
                  >
                    <option value="all">{adm.users.allStatus}</option>
                    <option value="active">{adm.users.active}</option>
                    <option value="suspended">{adm.users.suspended}</option>
                  </select>
                  <select
                    aria-label="Filter verification"
                    value={userVerifiedFilter}
                    onChange={(e) => {
                      setUserVerifiedFilter(e.target.value);
                      setUserPage(1);
                    }}
                  >
                    <option value="all">{adm.users.allVerified}</option>
                    <option value="verified">{adm.users.verified}</option>
                    <option value="unverified">{adm.users.unverified}</option>
                  </select>
                  <select
                    aria-label="Filter method"
                    value={userMethodFilter}
                    onChange={(e) => {
                      setUserMethodFilter(e.target.value);
                      setUserPage(1);
                    }}
                  >
                    <option value="all">{adm.users.allMethods}</option>
                    <option value="email">Email</option>
                    <option value="google">Google</option>
                    <option value="github">GitHub</option>
                  </select>
                  <select
                    aria-label="Sort users"
                    value={userSort}
                    onChange={(e) => {
                      setUserSort(e.target.value);
                      setUserPage(1);
                    }}
                  >
                    <option value="created_desc">{adm.users.sortNewest}</option>
                    <option value="last_active_desc">{adm.users.sortActive}</option>
                    <option value="name_asc">{adm.users.sortName}</option>
                    <option value="tokens_desc">{adm.users.sortTokens}</option>
                    <option value="cost_desc">{adm.users.sortCost}</option>
                  </select>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => void loadUsers()}
                    disabled={usersLoading}
                  >
                    <RefreshCw size={14} aria-hidden="true" />
                    <span>{usersLoading ? adm.refreshing : adm.refresh}</span>
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => void exportUsers()}
                  >
                    <Download size={14} aria-hidden="true" />
                    <span>{adm.exportCsv}</span>
                  </button>
                </div>
              </div>

              <div className="admin-card">
                <div className="admin-table-scroll">
                  <table className="admin-table admin-table-mobile-cards">
                    <thead>
                      <tr>
                        <th>{adm.users.colAccount}</th>
                        <th>{adm.users.colRole}</th>
                        <th>{adm.users.colStatus}</th>
                        <th>{adm.users.colDates}</th>
                        <th>{adm.users.colTokens}</th>
                        <th>{adm.users.colSpend}</th>
                        <th>{adm.users.colActions}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {usersLoading && usersData.items.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="admin-hint">
                            Loading accounts…
                          </td>
                        </tr>
                      ) : usersData.items.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="admin-hint">
                            No accounts matched your filters.
                          </td>
                        </tr>
                      ) : (
                        usersData.items.map((u) => (
                          <tr key={u.account_id}>
                            <td data-label="Account">
                              <div className="admin-user-cell-rich">
                                <span className="admin-user-avatar" aria-hidden="true">
                                  {userInitials(u.full_name, u.username, u.email)}
                                </span>
                                <div className="admin-user-cell">
                                  <div className="admin-user-title-line">
                                    <strong>{u.full_name || adm.users.unnamed}</strong>
                                    {u.username && (
                                      <span className="admin-handle-pill admin-mono">@{u.username}</span>
                                    )}
                                  </div>
                                  <span className="admin-mono">{u.email}</span>
                                </div>
                              </div>
                            </td>
                            <td data-label="Role">
                              <span className={`admin-pill ${u.role !== 'user' ? 'is-accent' : ''}`}>{u.role}</span>
                            </td>
                            <td data-label="Status">
                              <div className="admin-row-actions">
                                <span className={`admin-pill ${u.is_active ? 'is-ok' : 'is-danger'}`}>
                                  {u.is_active ? adm.users.active : adm.users.suspended}
                                </span>
                                {!u.verified && <span className="admin-pill is-warn">{adm.users.unverified}</span>}
                              </div>
                            </td>
                            <td data-label="Dates" className="admin-mono">
                              <div>{u.created_at.slice(0, 10)} · {u.registration_method}</div>
                              <div className="admin-hint">{u.last_active_at.slice(0, 16).replace('T', ' ')}</div>
                            </td>
                            <td data-label="Tokens / Reqs" className="admin-mono">
                              <div>{formatCompactNumber(u.total_tokens)}</div>
                              <div className="admin-hint">
                                {u.request_count} reqs ({u.active_sessions} sess)
                              </div>
                            </td>
                            <td data-label="Est. Spend" className="admin-mono">
                              {u.request_count > 0 && u.unpriced_requests === u.request_count
                                ? 'Unpriced'
                                : renderCost(u.cost_usd, u.cost_vnd)}
                              {u.unpriced_requests > 0 && (
                                <span className="admin-hint">{u.unpriced_requests} unpriced</span>
                              )}
                            </td>
                            <td data-label="Actions">
                              <div className="admin-row-actions">
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  onClick={() => setSelectedUserId(u.account_id)}
                                >
                                  <Sliders size={13} aria-hidden="true" />
                                  <span>{adm.users.manage}</span>
                                </button>
                                {u.account_id !== user.id && (
                                  <button
                                    type="button"
                                    className={`btn btn-sm ${u.is_active ? 'btn-danger' : 'btn-secondary'}`}
                                    onClick={() => void handleQuickSuspend(u)}
                                  >
                                    {u.is_active ? adm.users.suspend : adm.users.reactivate}
                                  </button>
                                )}
                              </div>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="admin-pagination">
                  <span className="admin-hint">
                    {adm.users.showingPage} {userPage} ({usersData.total} total)
                  </span>
                  <div className="admin-row-actions">
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={userPage <= 1}
                      onClick={() => setUserPage((p) => Math.max(1, p - 1))}
                    >
                      {adm.users.prev}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={userPage * 20 >= usersData.total}
                      onClick={() => setUserPage((p) => p + 1)}
                    >
                      {adm.users.next}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          )}

          {tab === 'runs' && overview && (
            <div className="admin-panel-stack">
              <div className="admin-toolbar">
                <div className="admin-search-box">
                  <Search size={15} aria-hidden="true" />
                  <input
                    type="search"
                    aria-label="Search agent runs"
                    placeholder="Search user email, request ID, run ID, or model…"
                    value={reqSearch}
                    onChange={(e) => {
                      setReqSearch(e.target.value);
                      setReqPage(1);
                    }}
                  />
                </div>

                <div className="admin-filter-group">
                  <select
                    aria-label="Filter model"
                    value={reqModelFilter}
                    onChange={(e) => {
                      setReqModelFilter(e.target.value);
                      setReqPage(1);
                    }}
                  >
                    <option value="all">All models</option>
                    {modelOptions.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="Filter status"
                    value={reqStatusFilter}
                    onChange={(e) => {
                      setReqStatusFilter(e.target.value);
                      setReqPage(1);
                    }}
                  >
                    <option value="all">All statuses</option>
                    <option value="success">Succeeded</option>
                    <option value="failed">Failed</option>
                    <option value="estimated">Estimated usage only</option>
                  </select>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={overviewLoading || !overview}
                    onClick={() => void exportRequests()}
                  >
                    <Download size={14} aria-hidden="true" />
                    <span>Export CSV</span>
                  </button>
                </div>
              </div>

              <div className="admin-card">
                <div className="admin-card-head">
                  <div>
                    <h3>Provider request ledger ({reqData.total.toLocaleString()})</h3>
                    <p>Each row is one provider attempt; an agent run may include several attempts. Window: {overview.period.date_from} → {overview.period.date_to} (UTC)</p>
                  </div>
                </div>
                <div className="admin-table-scroll">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>Time (UTC)</th>
                        <th>User</th>
                        <th>Operation / Run</th>
                        <th>Model</th>
                        <th>In / Out (Cached / Reas.)</th>
                        <th>Latency</th>
                        <th>Est. Cost</th>
                        <th>Telemetry</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {reqLoading && reqData.items.length === 0 ? (
                        <tr>
                          <td colSpan={9} className="admin-hint">
                            Loading agent runs…
                          </td>
                        </tr>
                      ) : reqData.items.length === 0 ? (
                        <tr>
                          <td colSpan={9} className="admin-hint">
                            No agent runs match these filters.
                          </td>
                        </tr>
                      ) : (
                        reqData.items.map((r) => (
                          <tr key={r.id}>
                            <td className="admin-mono">{r.created_at.slice(0, 19).replace('T', ' ')}</td>
                            <td className="admin-mono">{r.email}</td>
                            <td>
                              <div className="admin-mono">{r.operation}</div>
                              {(r.run_id || r.request_id) && (
                                <div className="admin-hint admin-mono">{(r.run_id || r.request_id || '').slice(0, 14)}</div>
                              )}
                            </td>
                            <td>
                              <div className="admin-mono">{r.model}</div>
                              <div className="admin-hint">{r.provider}</div>
                            </td>
                            <td className="admin-mono">
                              {r.input_tokens.toLocaleString()} / {r.output_tokens.toLocaleString()}
                              {(r.cached_tokens > 0 || r.reasoning_tokens > 0) && (
                                <div className="admin-hint">
                                  C:{r.cached_tokens.toLocaleString()} R:{r.reasoning_tokens.toLocaleString()}
                                </div>
                              )}
                            </td>
                            <td className="admin-mono">
                              {r.latency_ms > 0 ? `${Math.round(r.latency_ms)} ms` : '—'}
                            </td>
                            <td className="admin-mono">{renderCost(r.cost_usd, r.cost_vnd)}</td>
                            <td>
                              <div className="admin-row-actions">
                                <span className={`admin-pill ${r.usage_is_estimated ? 'is-warn' : 'is-ok'}`}>
                                  {r.usage_is_estimated ? 'Est. tokens' : 'Provider tokens'}
                                </span>
                                <span
                                  className={`admin-pill ${
                                    r.cost_usd === null
                                      ? 'is-warn'
                                      : r.cost_is_estimated
                                        ? 'is-accent'
                                        : 'is-ok'
                                  }`}
                                >
                                  {r.cost_usd === null
                                    ? 'Unpriced'
                                    : r.cost_is_estimated
                                      ? 'Est. cost'
                                      : 'Provider cost'}
                                </span>
                              </div>
                            </td>
                            <td>
                              <span
                                className={`admin-pill ${r.status.startsWith('success') ? 'is-ok' : 'is-danger'}`}
                              >
                                {r.status}
                              </span>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="admin-pagination">
                  <span className="admin-hint">
                    Page {reqPage} ({reqData.total} requests in window)
                  </span>
                  <div className="admin-row-actions">
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={reqPage <= 1}
                      onClick={() => setReqPage((p) => Math.max(1, p - 1))}
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={reqPage * 25 >= reqData.total}
                      onClick={() => setReqPage((p) => p + 1)}
                    >
                      Next
                    </button>
                  </div>
                </div>
              </div>
            </div>
          )}

          {tab === 'feedback' && (
            <div className="admin-section">
              <div className="admin-card insight-feedback-records">
                <div className="admin-card-head"><div><h3>Answer feedback</h3><p>Latest votes, with the question and answer that received them.</p></div></div>
                <div className="admin-toolbar">
                  <div className="admin-search-box" style={{ flex: 1, minWidth: 220 }}>
                    <Search size={14} aria-hidden="true" />
                    <input
                      type="search"
                      placeholder="Search user email, paper title, question, or answer…"
                      value={fbSearch}
                      aria-label="Search feedback" onChange={(e) => {setFbSearch(e.target.value);setFbPage(0);}}
                    />
                  </div>
                  <div className="admin-row-actions">
                    {(['all', 'like', 'dislike'] as const).map((v) => (
                      <button
                        key={v}
                        type="button"
                        className={`btn btn-sm ${fbVoteFilter === v ? 'btn-primary' : 'btn-secondary'}`}
                        onClick={() => {setFbVoteFilter(v);setFbPage(0);}}
                      >
                        {v === 'all' ? 'All' : v === 'like' ? 'Likes' : 'Dislikes'}
                      </button>
                    ))}
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => void loadFeedback()}
                    >
                      <RefreshCw size={13} aria-hidden="true" />
                      <span>{adm.refresh}</span>
                    </button>
                  </div>
                </div>

                <div className="admin-table-wrap">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>User</th>
                        <th>Vote</th>
                        <th>Paper &amp; Question</th>
                        <th>Answer Preview</th>
                        <th>Last vote</th>
                      </tr>
                    </thead>
                    <tbody>
                      {fbLoading ? (
                        <tr>
                          <td colSpan={5} style={{ textAlign: 'center', padding: 24 }}>
                            Loading feedback…
                          </td>
                        </tr>
                      ) : !fbData || fbData.items.length === 0 ? (
                        <tr>
                          <td colSpan={5} style={{ textAlign: 'center', padding: 24 }}>
                            No recorded feedback matches the current filter.
                          </td>
                        </tr>
                      ) : (
                        fbData.items.map((item) => (
                          <tr key={item.id}>
                            <td>
                              <strong>{item.full_name || item.email}</strong>
                              {item.full_name && <div className="admin-hint">{item.email}</div>}
                            </td>
                            <td>
                              {item.vote === 'like' ? (
                                <span className="admin-pill is-ok" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                                  <ThumbsUp size={12} aria-hidden="true" />
                                  <span>Like</span>
                                </span>
                              ) : item.vote === 'dislike' ? (
                                <span className="admin-pill is-danger" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                                  <ThumbsDown size={12} aria-hidden="true" />
                                  <span>Dislike</span>
                                </span>
                              ) : (
                                <span className="admin-pill">{item.rating}/5</span>
                              )}
                            </td>
                            <td style={{ maxWidth: 280 }}>
                              {item.paper_title && (
                                <div className="admin-hint" style={{ fontWeight: 600 }}>
                                  {item.paper_title}
                                </div>
                              )}
                              <div>{item.question || item.run_id || '—'}</div>
                            </td>
                            <td style={{ maxWidth: 320 }}>
                              <div className="admin-hint">
                                {item.answer_preview || item.comment || '—'}
                              </div>
                            </td>
                            <td className="admin-mono">
                              {new Date(item.updated_at * 1000).toLocaleString('en-GB',{timeZone:reportTimezone})}
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
                <div className="admin-pagination"><span className="admin-hint">{fbData?.total ?? 0} feedback records · page {fbPage + 1}</span><div className="admin-row-actions">
                  <button type="button" className="btn btn-secondary btn-sm" disabled={fbPage===0 || fbLoading} onClick={()=>setFbPage(p=>p-1)}>Previous</button>
                  <button type="button" className="btn btn-secondary btn-sm" disabled={fbLoading || (fbPage+1)*50 >= (fbData?.total??0)} onClick={()=>setFbPage(p=>p+1)}>Next</button>
                </div></div>
              </div>
            </div>
          )}

          {tab === 'reviews' && (
            <AdminReviewsPanel
              token={token}
              timezone={reportTimezone}
              revision={reportRevision}
              onUser={setSelectedUserId}
            />
          )}

          {isCreditPanelSection && (
            <AdminCreditsPanel
              token={token}
              currency={currency}
              usdToVndRate={overview?.cost.usd_to_vnd_rate ?? 25400}
              section={tab as AdminCreditsSection}
              users={overview?.tokens.by_user}
              auditLogs={overview?.audit_logs ?? []}
              onExportUsersCsv={exportUsers}
              onExportRequestsCsv={exportRequests}
              onUpdated={() => void loadOverview()}
            />
          )}
        </main>
      </div>

      {selectedUserId && (
        <AdminUserDrawer
          token={token}
          accountId={selectedUserId}
          viewerRole={overview?.viewer.role ?? user.role}
          viewerId={user.id}
          currency={currency}
          activityRange={range} activityDateFrom={appliedCustom.from} activityDateTo={appliedCustom.to}
          activityTimezone={reportTimezone} activityRate={overview?.cost.usd_to_vnd_rate??25400}
          onClose={() => setSelectedUserId(null)}
          onMutated={() => {
            void loadUsers();
            void loadOverview();
          }}
        />
      )}
    </div>
  );
};
