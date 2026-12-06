import type { Locale } from '../i18n.tsx';

export type AdminLocaleStrings = {
  home: string;
  workspace: string;
  signOut: string;
  refresh: string;
  refreshing: string;
  exportCsv: string;
  custom: string;
  rateLabel: string;
  navGroups: Record<'Workspace' | 'Finance' | 'System', string>;
  tabs: Record<
    'overview' | 'users' | 'runs' | 'feedback' | 'reviews' | 'analytics' | 'credits' | 'gift-codes' | 'plans' | 'health' | 'cache' | 'logs',
    { label: string; title: string; subtitle: string }
  >;
  kpi: {
    totalUsers: string;
    online: string;
    agentRuns: string;
    totalApiCost: string;
    totalRevenue: string;
    successRate: string;
    avgLatency: string;
    p95Latency: string;
    cachedTokens: string;
    activeSessions: string;
    verifiedRate: string;
    activeSubs: string;
    unitEconomicsTitle: string;
    unitEconomicsSub: string;
  };
  sections: {
    dailyActivity: string;
    tokenMixTitle: string;
    tokenMixSub: string;
    modelMixTitle: string;
    modelMixSub: string;
    systemHealth: string;
    userGrowth: string;
    regChannels: string;
    topAccounts: string;
    topAccountsSub: string;
    viewRuns: string;
    analytics: string;
  };
  users: {
    searchPlaceholder: string;
    allRoles: string;
    allStatus: string;
    active: string;
    suspended: string;
    allVerified: string;
    verified: string;
    unverified: string;
    allMethods: string;
    sortNewest: string;
    sortActive: string;
    sortTokens: string;
    sortCost: string;
    sortName: string;
    colAccount: string;
    colRole: string;
    colStatus: string;
    colMethod: string;
    colDates: string;
    colTokens: string;
    colSpend: string;
    colActions: string;
    unnamed: string;
    manage: string;
    suspend: string;
    reactivate: string;
    showingPage: string;
    prev: string;
    next: string;
  };
};

const EN: AdminLocaleStrings = {
  home: 'Home',
  workspace: 'Workspace',
  signOut: 'Sign out',
  refresh: 'Refresh',
  refreshing: 'Refreshing…',
  exportCsv: 'Export CSV',
  custom: 'Custom',
  rateLabel: 'Rate',
  navGroups: { Workspace: 'Workspace', Finance: 'Finance', System: 'System' },
  tabs: {
    overview: {
      label: 'Overview',
      title: 'Overview',
      subtitle: 'Live users, agent activity, actual API costs vs service revenue, and system health.',
    },
    users: {
      label: 'Users',
      title: 'Users',
      subtitle: 'Memorable names, @handles, RBAC roles, active sessions, and per-user quota caps.',
    },
    runs: {
      label: 'Agent Runs',
      title: 'Agent Runs',
      subtitle: 'AI request ledger, latency, token usage, telemetry confidence, and error diagnostics.',
    },
    feedback: {
      label: 'Answer Feedback',
      title: 'Answer Feedback',
      subtitle: 'User Like / Dislike votes collected from agent responses with paper and question context.',
    },
    reviews: {
      label: 'User Reviews',
      title: 'User Reviews',
      subtitle: 'Overall 1–5 star ratings and written user feedback (one review per user).',
    },
    analytics: {
      label: 'Analytics',
      title: 'Analytics',
      subtitle: 'Model, operation, and role consumption breakdowns with daily/weekly/monthly trends.',
    },
    credits: {
      label: 'Credits & Billing',
      title: 'Credits & Billing',
      subtitle: 'Lifetime platform ledger distinguishing cash revenue, service charges, and API costs.',
    },
    'gift-codes': {
      label: 'Gift Codes',
      title: 'Gift Codes',
      subtitle: 'Promotional & welcome campaigns, redemption progress, editing, and deletion.',
    },
    plans: {
      label: 'Plans',
      title: 'Plans',
      subtitle: 'Free, Research Pro, and Research Max tiers, manual grants, model tariffs, and budgets.',
    },
    health: {
      label: 'System Health',
      title: 'System Health',
      subtitle: 'Single-process runtime health, RAM/DB footprint, active agent runs, and SSE limits.',
    },
    cache: {
      label: 'Cache & Storage',
      title: 'Cache & Storage',
      subtitle: 'Memory and persistent SSD artifact caches, hit rates, retention TTL, and size budgets.',
    },
    logs: {
      label: 'Logs',
      title: 'Logs',
      subtitle: 'Runtime error logs, immutable administrator audit trail, and compliance CSV exports.',
    },
  },
  kpi: {
    totalUsers: 'Total Users',
    online: 'online',
    agentRuns: 'Agent Runs',
    totalApiCost: 'Total API Cost',
    totalRevenue: 'Total Revenue',
    successRate: 'Run Success Rate',
    avgLatency: 'Avg Latency',
    p95Latency: 'P95 Latency',
    cachedTokens: 'Cache Efficiency',
    activeSessions: 'Active Sessions',
    verifiedRate: 'Verified Accounts',
    activeSubs: 'Gross Margin',
    unitEconomicsTitle: 'Semagist Admin · API Unit Economics',
    unitEconomicsSub: 'Internal inference cost vs. user pricing basis (hidden from end users).',
  },
  sections: {
    dailyActivity: 'Daily Research Activity',
    tokenMixTitle: 'Token Composition',
    tokenMixSub: 'Input, output, cached, and reasoning tokens across this window',
    modelMixTitle: 'Model Consumption',
    modelMixSub: 'Requests, token volume, and cost share per model',
    systemHealth: 'System Health & Capacity',
    userGrowth: 'User Growth & Registrations',
    regChannels: 'Registration Channels',
    topAccounts: 'Top Accounts by Usage',
    topAccountsSub: 'Selected window · Click any user to set @username, limits, or inspect logs',
    viewRuns: 'View Agent Runs',
    analytics: 'Analytics',
  },
  users: {
    searchPlaceholder: 'Search @username, name, email, or account ID…',
    allRoles: 'All roles',
    allStatus: 'All status',
    active: 'Active',
    suspended: 'Suspended',
    allVerified: 'All verified',
    verified: 'Verified',
    unverified: 'Unverified',
    allMethods: 'All methods',
    sortNewest: 'Newest registered',
    sortActive: 'Recently active',
    sortTokens: 'Highest tokens',
    sortCost: 'Highest spend',
    sortName: 'Name (A–Z)',
    colAccount: 'User & @Handle',
    colRole: 'Role',
    colStatus: 'Status',
    colMethod: 'Method',
    colDates: 'Registered / Last Active',
    colTokens: 'Tokens / Reqs',
    colSpend: 'Est. Spend (All-time)',
    colActions: 'Actions',
    unnamed: 'Unnamed user',
    manage: 'Manage',
    suspend: 'Suspend',
    reactivate: 'Reactivate',
    showingPage: 'Showing page',
    prev: 'Previous',
    next: 'Next',
  },
};

const VI: AdminLocaleStrings = {
  home: 'Trang chủ',
  workspace: 'Không gian làm việc',
  signOut: 'Đăng xuất',
  refresh: 'Làm mới',
  refreshing: 'Đang làm mới…',
  exportCsv: 'Xuất CSV',
  custom: 'Tùy chọn',
  rateLabel: 'Tỷ giá',
  navGroups: { Workspace: 'Tổng thể', Finance: 'Tài chính', System: 'Hệ thống' },
  tabs: {
    overview: {
      label: 'Tổng quan',
      title: 'Tổng quan hệ thống',
      subtitle: 'Người dùng trực tuyến, hoạt động AI Agent, chi phí API thực tế so với doanh thu và sức khỏe hệ thống.',
    },
    users: {
      label: 'Người dùng',
      title: 'Quản lý người dùng',
      subtitle: 'Tên dễ nhớ, @username tìm kiếm nhanh, phân quyền RBAC, phiên đăng nhập và hạn mức từng tài khoản.',
    },
    runs: {
      label: 'Lịch sử Agent',
      title: 'Nhật ký chạy Agent',
      subtitle: 'Chi tiết truy vấn AI, độ trễ, token tiêu thụ, độ tin cậy telemetry và chẩn đoán lỗi.',
    },
    feedback: {
      label: 'Đánh giá câu trả lời',
      title: 'Đánh giá Like / Dislike',
      subtitle: 'Thu thập lượt Like / Dislike từ người dùng kèm bài báo, câu hỏi và câu trả lời của Agent.',
    },
    reviews: {
      label: 'Đánh giá người dùng',
      title: 'Đánh giá & Nhận xét (1–5 sao)',
      subtitle: 'Điểm trung bình, phân bổ theo từng mức sao và bình luận chi tiết của từng người dùng.',
    },
    analytics: {
      label: 'Phân tích',
      title: 'Phân tích & Thống kê',
      subtitle: 'Phân bổ tiêu thụ theo mô hình, tác vụ và vai trò theo ngày/tuần/tháng.',
    },
    credits: {
      label: 'Credits & Thanh toán',
      title: 'Credits & Thanh toán',
      subtitle: 'Sổ cái toàn hệ thống tách biệt doanh thu tiền mặt, phí dịch vụ và chi phí API.',
    },
    'gift-codes': {
      label: 'Mã quà tặng',
      title: 'Quản lý Gift Code',
      subtitle: 'Tạo, chỉnh sửa, bật/tắt hoặc xóa mã khuyến mãi và chiến dịch thưởng Credit.',
    },
    plans: {
      label: 'Gói dịch vụ',
      title: 'Gói dịch vụ & Hạn mức',
      subtitle: 'Cấu hình Free, Research Pro, Research Max, cấp gói thủ công, đơn giá model và ngân sách.',
    },
    health: {
      label: 'Sức khỏe hệ thống',
      title: 'Tình trạng hệ thống',
      subtitle: 'Giám sát RAM, kích thước SQLite, tiến trình Agent đang chạy và giới hạn SSE.',
    },
    cache: {
      label: 'Bộ nhớ đệm',
      title: 'Cache & Lưu trữ',
      subtitle: 'Bộ nhớ đệm RAM và SSD, tỷ lệ cache hit, TTL lưu giữ và dung lượng.',
    },
    logs: {
      label: 'Nhật ký',
      title: 'Nhật ký & Kiểm toán',
      subtitle: 'Log lỗi vận hành, nhật ký thao tác Admin bất biến và xuất báo cáo CSV.',
    },
  },
  kpi: {
    totalUsers: 'Tổng người dùng',
    online: 'trực tuyến',
    agentRuns: 'Lượt chạy Agent',
    totalApiCost: 'Tổng chi phí API',
    totalRevenue: 'Tổng doanh thu',
    successRate: 'Tỷ lệ thành công',
    avgLatency: 'Độ trễ trung bình',
    p95Latency: 'Độ trễ P95',
    cachedTokens: 'Tỷ lệ Cache Token',
    activeSessions: 'Phiên hoạt động',
    verifiedRate: 'Tài khoản xác thực',
    activeSubs: 'Biên chênh lệch',
    unitEconomicsTitle: 'Semagist Admin · Kinh tế đơn vị API',
    unitEconomicsSub: 'Chi phí inference nội bộ so với giá bán người dùng (chỉ Admin xem được).',
  },
  sections: {
    dailyActivity: 'Biểu đồ hoạt động nghiên cứu hàng ngày',
    tokenMixTitle: 'Cơ cấu Token tiêu thụ',
    tokenMixSub: 'Tỷ trọng token đầu vào, đầu ra, cache và reasoning trong kỳ',
    modelMixTitle: 'Phân bổ theo Model AI',
    modelMixSub: 'Số lượt gọi, lượng token và tỷ trọng chi phí từng model',
    systemHealth: 'Sức khỏe & Tài nguyên hệ thống',
    userGrowth: 'Tăng trưởng & Đăng ký người dùng',
    regChannels: 'Kênh đăng ký tài khoản',
    topAccounts: 'Top tài khoản tiêu thụ nhiều nhất',
    topAccountsSub: 'Trong khung thời gian chọn · Nhấn vào người dùng để đặt tên/@username, hạn mức hoặc xem log',
    viewRuns: 'Xem Agent Runs',
    analytics: 'Phân tích chi tiết',
  },
  users: {
    searchPlaceholder: 'Tìm @username, tên hiển thị, email hoặc mã tài khoản…',
    allRoles: 'Mọi vai trò',
    allStatus: 'Mọi trạng thái',
    active: 'Đang hoạt động',
    suspended: 'Đã khóa',
    allVerified: 'Mọi xác thực',
    verified: 'Đã xác thực',
    unverified: 'Chưa xác thực',
    allMethods: 'Mọi phương thức',
    sortNewest: 'Đăng ký mới nhất',
    sortActive: 'Hoạt động gần đây',
    sortTokens: 'Token cao nhất',
    sortCost: 'Chi phí cao nhất',
    sortName: 'Theo tên (A–Z)',
    colAccount: 'Người dùng & @Handle',
    colRole: 'Vai trò',
    colStatus: 'Trạng thái',
    colMethod: 'Đăng ký',
    colDates: 'Ngày tạo / Hoạt động cuối',
    colTokens: 'Token / Lượt gọi',
    colSpend: 'Chi phí ước tính',
    colActions: 'Thao tác',
    unnamed: 'Chưa đặt tên',
    manage: 'Quản lý',
    suspend: 'Khóa',
    reactivate: 'Mở khóa',
    showingPage: 'Trang',
    prev: 'Trước',
    next: 'Sau',
  },
};

const FR: AdminLocaleStrings = {
  ...EN,
  home: 'Accueil',
  workspace: 'Espace',
  signOut: 'Déconnexion',
  refresh: 'Actualiser',
  refreshing: 'Actualisation…',
  exportCsv: 'Exporter CSV',
  custom: 'Personnalisé',
  navGroups: { Workspace: 'Espace', Finance: 'Finance', System: 'Système' },
  tabs: {
    ...EN.tabs,
    overview: { ...EN.tabs.overview, label: 'Vue d’ensemble', title: 'Vue d’ensemble' },
    users: { ...EN.tabs.users, label: 'Utilisateurs', title: 'Utilisateurs' },
    runs: { ...EN.tabs.runs, label: 'Exécutions Agent', title: 'Exécutions Agent' },
    feedback: { ...EN.tabs.feedback, label: 'Avis réponses', title: 'Avis sur les réponses' },
    reviews: { ...EN.tabs.reviews, label: 'Avis utilisateurs', title: 'Avis utilisateurs (1–5★)' },
    analytics: { ...EN.tabs.analytics, label: 'Analytique', title: 'Analytique' },
    credits: { ...EN.tabs.credits, label: 'Crédits & Facturation', title: 'Crédits & Facturation' },
    'gift-codes': { ...EN.tabs['gift-codes'], label: 'Codes cadeaux', title: 'Codes cadeaux' },
    plans: { ...EN.tabs.plans, label: 'Forfaits', title: 'Forfaits' },
    health: { ...EN.tabs.health, label: 'Santé système', title: 'Santé système' },
    cache: { ...EN.tabs.cache, label: 'Cache & Stockage', title: 'Cache & Stockage' },
    logs: { ...EN.tabs.logs, label: 'Journaux', title: 'Journaux' },
  },
};

const DE: AdminLocaleStrings = {
  ...EN,
  home: 'Startseite',
  workspace: 'Arbeitsbereich',
  signOut: 'Abmelden',
  refresh: 'Aktualisieren',
  refreshing: 'Aktualisiere…',
  exportCsv: 'CSV exportieren',
  custom: 'Benutzerdef.',
  navGroups: { Workspace: 'Arbeitsbereich', Finance: 'Finanzen', System: 'System' },
  tabs: {
    ...EN.tabs,
    overview: { ...EN.tabs.overview, label: 'Übersicht', title: 'Übersicht' },
    users: { ...EN.tabs.users, label: 'Nutzer', title: 'Nutzer' },
    feedback: { ...EN.tabs.feedback, label: 'Antwort-Feedback', title: 'Antwort-Feedback' },
    reviews: { ...EN.tabs.reviews, label: 'Nutzerbewertungen', title: 'Nutzerbewertungen (1–5★)' },
    'gift-codes': { ...EN.tabs['gift-codes'], label: 'Geschenkcodes', title: 'Geschenkcodes' },
    plans: { ...EN.tabs.plans, label: 'Tarife', title: 'Tarife' },
    logs: { ...EN.tabs.logs, label: 'Protokolle', title: 'Protokolle' },
  },
};

const ZH: AdminLocaleStrings = {
  ...EN,
  home: '首页',
  workspace: '工作区',
  signOut: '退出登录',
  refresh: '刷新',
  refreshing: '刷新中…',
  exportCsv: '导出 CSV',
  custom: '自定义',
  navGroups: { Workspace: '工作区', Finance: '财务', System: '系统' },
  tabs: {
    ...EN.tabs,
    overview: { ...EN.tabs.overview, label: '概览', title: '概览' },
    users: { ...EN.tabs.users, label: '用户管理', title: '用户管理' },
    runs: { ...EN.tabs.runs, label: 'Agent 记录', title: 'Agent 记录' },
    feedback: { ...EN.tabs.feedback, label: '回答评价', title: '点赞与点踩记录' },
    reviews: { ...EN.tabs.reviews, label: '用户评分与反馈', title: '用户评分与评论（1–5星）' },
    analytics: { ...EN.tabs.analytics, label: '统计分析', title: '统计分析' },
    credits: { ...EN.tabs.credits, label: '积分与账单', title: '积分与账单' },
    'gift-codes': { ...EN.tabs['gift-codes'], label: '礼品码', title: '礼品码' },
    plans: { ...EN.tabs.plans, label: '套餐方案', title: '套餐方案' },
    health: { ...EN.tabs.health, label: '系统健康', title: '系统健康' },
    cache: { ...EN.tabs.cache, label: '缓存与存储', title: '缓存与存储' },
    logs: { ...EN.tabs.logs, label: '系统日志', title: '系统日志' },
  },
};

const ES: AdminLocaleStrings = {
  ...EN,
  home: 'Inicio',
  workspace: 'Espacio',
  signOut: 'Cerrar sesión',
  refresh: 'Actualizar',
  refreshing: 'Actualizando…',
  exportCsv: 'Exportar CSV',
  custom: 'Personalizado',
  navGroups: { Workspace: 'Espacio', Finance: 'Finanzas', System: 'Sistema' },
  tabs: {
    ...EN.tabs,
    overview: { ...EN.tabs.overview, label: 'Resumen', title: 'Resumen' },
    users: { ...EN.tabs.users, label: 'Usuarios', title: 'Usuarios' },
    feedback: { ...EN.tabs.feedback, label: 'Valoraciones', title: 'Valoraciones de respuestas' },
    reviews: { ...EN.tabs.reviews, label: 'Reseñas de usuarios', title: 'Reseñas de usuarios (1–5★)' },
    'gift-codes': { ...EN.tabs['gift-codes'], label: 'Códigos regalo', title: 'Códigos regalo' },
    plans: { ...EN.tabs.plans, label: 'Planes', title: 'Planes' },
    logs: { ...EN.tabs.logs, label: 'Registros', title: 'Registros' },
  },
};

const ADMIN_LOCALES: Record<Locale, AdminLocaleStrings> = {
  en: EN,
  vi: VI,
  fr: FR,
  de: DE,
  zh: ZH,
  es: ES,
};

export function getAdminStrings(language: Locale): AdminLocaleStrings {
  return ADMIN_LOCALES[language] ?? EN;
}
