import type { Locale } from '../i18n';

export interface StemCopy {
  title: string;
  subtitle: string;
  tabSearch: string;
  tabSaved: string;
  tabFeed: string;
  allDisciplines: string;
  allGroups: string;
  placeholder: string;
  placeholderOpenalex: string;
  placeholderCombined: string;
  doiPlaceholder: string;
  search: string;
  resolveDoi: string;
  searching: string;
  empty: string;
  emptySaved: string;
  savedIntro: string;
  savedFilteredEmpty: string;
  emptyFeed: string;
  partialPrefix: string;
  officialSource: string;
  openSource: string;
  metadataOnly: string;
  abstractLabel: string;
  readerReady: string;
  read: string;
  savedEditions: string;
  save: string;
  saved: string;
  remove: string;
  cite: string;
  copyCitation: string;
  copyLink: string;
  copyDoi: string;
  copied: string;
  linkCopied: string;
  doiCopied: string;
  more: string;
  retry: string;
  showMoreAbstract: string;
  showLessAbstract: string;
  scopeAll: string;
  scopeTitle: string;
  scopeAuthor: string;
  sortRelevance: string;
  sortNewest: string;
  sortOldest: string;
  collection: string;
  tags: string;
  readingStatus: string;
  editLibraryMeta: string;
  update: string;
  cancel: string;
  allCollections: string;
  allStatuses: string;
  statusUnread: string;
  statusReading: string;
  statusCompleted: string;
  statusArchived: string;
  filterSavedPlaceholder: string;
  versions: string;
  references: string;
  citedBy: string;
  related: string;
  linksAndReviews: string;
  codeAndReviews: string;
  unverifiedLinks: string;
  unverifiedBadge: string;
  sourceAbstractBadge: string;
  sourceGithubBadge: string;
  sourceHfBadge: string;
  noResourcesFound: string;
  starsLabel: string;
  downloadsLabel: string;
  sourceExcerpts: string;
  aiOverview: string;
  aiOverviewNotice: string;
  aiOverviewRun: string;
  aiOverviewMissing: string;
  topicContribution: string;
  topicMethod: string;
  topicFindings: string;
  topicLimitations: string;
  checkPublicDetails: string;
  license: string;
  followSearch: string;
  feedTitle: string;
  feedHint: string;
  feedDisciplinesHeading: string;
  feedTracksHeading: string;
  feedFollowingHeading: string;
  feedCustomTopic: string;
  feedManageTopics: string;
  feedHideTopics: string;
  feedFollowCurrent: string;
  feedInspect: string;
  feedLimitReached: string;
  followPlaceholder: string;
  followedSearches: string;
  refreshFeed: string;
  unfollow: string;
  dismiss: string;
  noResults: string;
  unavailable: string;
  previewImport: string;
  importEligible: string;
  importRetain: string;
  importHint: string;
  tryExamples: string;
  openalexHint: string;
  combinedHint: string;
  crossrefHint: string;
  hintArxiv: string;
  hintOpenalex: string;
  hintCombined: string;
  hintCrossref: string;
  hintSaved: string;
  hintFeed: string;
  hintScopeAll: string;
  hintScopeTitle: string;
  hintScopeAuthor: string;
  guideTitle: string;
  guideToggle: string;
  guideSources: string;
  guideTools: string;
  guideBackSearch: string;
  sourceArxiv: string;
  sourceOpenalex: string;
  sourceCombined: string;
  sourceCrossref: string;
  sourceLabel: string;
  scopeLabel: string;
  sortLabel: string;
  clearFilter: string;
  closePanel: string;
  moreAuthors: string;
  statusRateLimited: string;
  statusBudgetExhausted: string;
  statusUnavailable: string;
  statusNotFound: string;
  statusRestricted: string;
  statusUnsupported: string;
  errInvalidDoi: string;
  errNotFound: string;
  errRateLimited: string;
  errConflict: string;
  errInvalidQuery: string;
  errOverviewUnavailable: string;
  errGeneric: string;
}

const EN: StemCopy = {
  title: 'Explore STEM',
  subtitle: 'arXiv across 8 disciplines, OpenAlex citation graph & Crossref DOI',
  tabSearch: 'Search',
  tabSaved: 'Saved editions',
  tabFeed: 'Research Feed',
  allDisciplines: 'All STEM disciplines',
  allGroups: 'All fields',
  placeholder: 'Search title, author, topic, or arXiv ID (e.g. Attention Is All You Need, 1706.03762)',
  placeholderOpenalex: 'Search journal papers, topics, or cited works…',
  placeholderCombined: 'Search arXiv & OpenAlex together…',
  doiPlaceholder: 'Paste a DOI or DOI URL (e.g. 10.1038/nature14539)',
  search: 'Search',
  resolveDoi: 'Resolve DOI',
  searching: 'Searching…',
  empty: 'No matching works found. Try broader keywords or another source.',
  emptySaved: 'Build your reading list: choose Save on any search result. Each saved edition keeps its own reading status.',
  savedIntro: 'Your saved paper versions, in one place. Use Organize on a paper to add a collection, tags, or reading status.',
  savedFilteredEmpty: 'No saved papers match these filters. Clear them to see your reading list.',
  emptyFeed: 'Start with a discipline or research track above. Select a topic to follow it and load matching arXiv papers; use Refresh feed to check again later.',
  partialPrefix: 'Some sources are temporarily unavailable',
  officialSource: 'Official source',
  openSource: 'Open source',
  metadataOnly: 'Metadata only',
  abstractLabel: 'Abstract',
  readerReady: 'Reader ready',
  read: 'Read',
  savedEditions: 'Saved editions',
  save: 'Save',
  saved: 'Saved',
  remove: 'Remove',
  cite: 'Cite',
  copyCitation: 'Copy citation',
  copyLink: 'Copy link',
  copyDoi: 'Copy DOI',
  copied: 'Citation copied',
  linkCopied: 'Link copied',
  doiCopied: 'DOI copied',
  more: 'Load more',
  retry: 'Try again',
  showMoreAbstract: 'Show full abstract',
  showLessAbstract: 'Show less',
  scopeAll: 'Full metadata',
  scopeTitle: 'Title only',
  scopeAuthor: 'Author',
  sortRelevance: 'Relevance',
  sortNewest: 'Newest',
  sortOldest: 'Oldest',
  collection: 'Collection',
  tags: 'Tags, comma separated',
  readingStatus: 'Reading status',
  editLibraryMeta: 'Organize',
  update: 'Update',
  cancel: 'Cancel',
  allCollections: 'All collections',
  allStatuses: 'All statuses',
  statusUnread: 'Unread',
  statusReading: 'Reading',
  statusCompleted: 'Completed',
  statusArchived: 'Archived',
  filterSavedPlaceholder: 'Filter saved papers by title, tag, or ID…',
  versions: 'Versions',
  references: 'References',
  citedBy: 'Cited by',
  related: 'Related',
  linksAndReviews: 'Code & reviews',
  codeAndReviews: 'Code, models & reviews',
  unverifiedLinks: 'Code, models & reviews',
  unverifiedBadge: 'In abstract',
  sourceAbstractBadge: 'In abstract',
  sourceGithubBadge: 'GitHub · arXiv mention',
  sourceHfBadge: 'Hugging Face · arXiv tag',
  noResourcesFound: 'No public GitHub repositories, Hugging Face assets, or OpenReview forums found for this edition.',
  starsLabel: 'stars',
  downloadsLabel: 'downloads',
  sourceExcerpts: 'Source excerpts',
  aiOverview: 'AI overview',
  aiOverviewNotice: 'Extractive summary grounded strictly in the public arXiv abstract. Displays exact verbatim sentences.',
  aiOverviewRun: 'Generate overview',
  aiOverviewMissing: 'Not explicitly stated in abstract',
  topicContribution: 'Contribution',
  topicMethod: 'Method',
  topicFindings: 'Findings',
  topicLimitations: 'Limitations',
  checkPublicDetails: 'Check public details',
  license: 'License',
  followSearch: 'Follow topic',
  feedTitle: 'Research Feed',
  feedHint: 'Follow up to 12 topics for a personal arXiv reading feed. Pick a discipline or track to begin, then use Refresh feed for new papers.',
  feedDisciplinesHeading: 'STEM disciplines',
  feedTracksHeading: 'Research tracks',
  feedFollowingHeading: 'Following',
  feedCustomTopic: 'Custom topic',
  feedManageTopics: 'Manage topics',
  feedHideTopics: 'Done',
  feedFollowCurrent: 'Follow current search',
  feedInspect: 'Inspect',
  feedLimitReached: 'You can follow up to 12 topics at once. Unfollow one to add another.',
  followPlaceholder: 'Optional keyword or arXiv category (e.g. cs.RO, sparse autoencoders)',
  followedSearches: 'Followed topics',
  refreshFeed: 'Refresh feed',
  unfollow: 'Unfollow',
  dismiss: 'Dismiss',
  noResults: 'No results',
  unavailable: 'Temporarily unavailable',
  previewImport: 'Preview browser import',
  importEligible: 'Import eligible editions',
  importRetain: 'Local originals stay untouched on this device. Only paper IDs and saved dates are sent.',
  importHint: 'Bring previously saved browser papers into your synced STEM library.',
  tryExamples: 'Try:',
  openalexHint: 'Bibliographic metadata and citation graph via OpenAlex.',
  combinedHint: 'Fused ranking combining arXiv preprints and OpenAlex works.',
  crossrefHint: 'Resolve a published DOI directly via Crossref metadata.',
  hintArxiv: 'Find research preprints by topic, title, author, or arXiv ID. Eligible papers open in the Reader for AI Q&A.',
  hintOpenalex: 'Explore research across journals and disciplines, with citation counts and related works. Open source links for full text.',
  hintCombined: 'Search arXiv preprints and the broader OpenAlex catalog together. Choose this for wider coverage in one result list.',
  hintCrossref: 'Have a DOI? Paste it to look up a specific paper, its publication details, source link, and exportable citation.',
  hintSaved: 'Keep specific paper versions in your synced reading list. Add collections, tags, and reading status with Organize.',
  hintFeed: 'Follow disciplines or research topics, then refresh to find new arXiv papers. Your topics stay saved for the next visit.',
  hintScopeAll: 'Searches paper details such as title, abstract, authors, and ID. This does not search the full paper text.',
  hintScopeTitle: 'Matches words in paper titles only.',
  hintScopeAuthor: 'Matches author names on arXiv.',
  guideTitle: 'How to choose a source & tool',
  guideToggle: 'Search guide',
  guideSources: 'Search sources',
  guideTools: 'Workspace tools',
  guideBackSearch: 'Back to search',
  sourceArxiv: 'arXiv',
  sourceOpenalex: 'OpenAlex',
  sourceCombined: 'arXiv + OpenAlex',
  sourceCrossref: 'Crossref DOI',
  sourceLabel: 'Source',
  scopeLabel: 'Match',
  sortLabel: 'Sort',
  clearFilter: 'Clear filter',
  closePanel: 'Close',
  moreAuthors: 'more',
  statusRateLimited: 'rate limited',
  statusBudgetExhausted: 'daily quota reached',
  statusUnavailable: 'unavailable',
  statusNotFound: 'not found',
  statusRestricted: 'restricted',
  statusUnsupported: 'not enabled',
  errInvalidDoi: 'Enter a valid DOI (for example 10.1038/nature14539).',
  errNotFound: 'No record was found for that identifier.',
  errRateLimited: 'This source is temporarily rate limited. Please wait a moment and try again.',
  errConflict: 'This item changed in another session. Your list has been refreshed.',
  errInvalidQuery: 'Enter a keyword, arXiv ID, or choose a discipline.',
  errOverviewUnavailable: 'AI overview could not be generated right now. Please try again shortly.',
  errGeneric: 'Could not complete the request. Please try again.',
};

const VI: StemCopy = {
  title: 'Khám phá STEM',
  subtitle: 'arXiv 8 nhóm ngành khoa học, đồ thị trích dẫn OpenAlex & Crossref DOI',
  tabSearch: 'Tìm kiếm',
  tabSaved: 'Đã lưu',
  tabFeed: 'Bảng tin nghiên cứu',
  allDisciplines: 'Mọi chuyên ngành STEM',
  allGroups: 'Tất cả nhóm ngành',
  placeholder: 'Tìm tiêu đề, tác giả, chủ đề hoặc mã arXiv (vd: Attention Is All You Need, 1706.03762)',
  placeholderOpenalex: 'Tìm bài báo tạp chí, chủ đề hoặc công trình được trích dẫn…',
  placeholderCombined: 'Tìm đồng thời trên arXiv và OpenAlex…',
  doiPlaceholder: 'Dán mã DOI hoặc liên kết (vd: 10.1038/nature14539)',
  search: 'Tìm kiếm',
  resolveDoi: 'Tra cứu DOI',
  searching: 'Đang tìm…',
  empty: 'Không tìm thấy bài báo phù hợp. Hãy thử từ khóa rộng hơn hoặc đổi nguồn.',
  emptySaved: 'Tạo danh sách đọc bằng nút Lưu trên kết quả tìm kiếm. Mỗi phiên bản đã lưu có trạng thái đọc riêng.',
  savedIntro: 'Các phiên bản bài báo bạn đã lưu. Chọn Phân loại trên từng bài để thêm bộ sưu tập, thẻ hoặc trạng thái đọc.',
  savedFilteredEmpty: 'Không có bài đã lưu khớp với bộ lọc. Xóa bộ lọc để xem lại danh sách đọc.',
  emptyFeed: 'Bắt đầu với chuyên ngành hoặc hướng nghiên cứu ở trên. Chọn chủ đề để theo dõi và tải bài arXiv phù hợp; chọn Cập nhật bảng tin khi muốn xem bài mới.',
  partialPrefix: 'Một số nguồn tạm thời gián đoạn',
  officialSource: 'Nguồn chính thức',
  openSource: 'Mở nguồn gốc',
  metadataOnly: 'Chỉ thư mục',
  abstractLabel: 'Tóm tắt',
  readerReady: 'Sẵn sàng đọc',
  read: 'Đọc',
  savedEditions: 'Các phiên bản đã lưu',
  save: 'Lưu',
  saved: 'Đã lưu',
  remove: 'Bỏ lưu',
  cite: 'Trích dẫn',
  copyCitation: 'Sao chép trích dẫn',
  copyLink: 'Sao chép liên kết',
  copyDoi: 'Sao chép DOI',
  copied: 'Đã sao chép trích dẫn',
  linkCopied: 'Đã sao chép liên kết',
  doiCopied: 'Đã sao chép DOI',
  more: 'Xem thêm',
  retry: 'Thử lại',
  showMoreAbstract: 'Xem toàn bộ tóm tắt',
  showLessAbstract: 'Thu gọn',
  scopeAll: 'Toàn bộ thông tin',
  scopeTitle: 'Chỉ tiêu đề',
  scopeAuthor: 'Tác giả',
  sortRelevance: 'Liên quan nhất',
  sortNewest: 'Mới nhất',
  sortOldest: 'Cũ nhất',
  collection: 'Bộ sưu tập',
  tags: 'Thẻ, phân cách bằng dấu phẩy',
  readingStatus: 'Trạng thái đọc',
  editLibraryMeta: 'Phân loại',
  update: 'Cập nhật',
  cancel: 'Hủy',
  allCollections: 'Mọi bộ sưu tập',
  allStatuses: 'Mọi trạng thái',
  statusUnread: 'Chưa đọc',
  statusReading: 'Đang đọc',
  statusCompleted: 'Đã đọc',
  statusArchived: 'Lưu trữ',
  filterSavedPlaceholder: 'Lọc bài đã lưu theo tiêu đề, thẻ hoặc mã…',
  versions: 'Phiên bản',
  references: 'Tài liệu tham khảo',
  citedBy: 'Được trích dẫn',
  related: 'Bài liên quan',
  linksAndReviews: 'Mã nguồn & phản biện',
  codeAndReviews: 'Mã nguồn, mô hình & phản biện',
  unverifiedLinks: 'Mã nguồn, mô hình & phản biện',
  unverifiedBadge: 'Trong tóm tắt',
  sourceAbstractBadge: 'Trong tóm tắt',
  sourceGithubBadge: 'GitHub · nhắc mã arXiv',
  sourceHfBadge: 'Hugging Face · gắn thẻ arXiv',
  noResourcesFound: 'Chưa tìm thấy kho GitHub công khai, mô hình Hugging Face hay phản biện OpenReview cho phiên bản này.',
  starsLabel: 'sao',
  downloadsLabel: 'lượt tải',
  sourceExcerpts: 'Trích đoạn gốc',
  aiOverview: 'Tổng quan AI',
  aiOverviewNotice: 'Tóm tắt trích xuất chặt chẽ từ phần tóm tắt công khai trên arXiv. Hiển thị nguyên văn các câu được chọn.',
  aiOverviewRun: 'Tạo tổng quan',
  aiOverviewMissing: 'Không nêu rõ trong tóm tắt',
  topicContribution: 'Đóng góp',
  topicMethod: 'Phương pháp',
  topicFindings: 'Kết quả chính',
  topicLimitations: 'Hạn chế',
  checkPublicDetails: 'Xem thông tin công khai',
  license: 'Giấy phép',
  followSearch: 'Theo dõi chủ đề',
  feedTitle: 'Bảng tin nghiên cứu',
  feedHint: 'Theo dõi tối đa 12 chủ đề để tạo bảng tin arXiv riêng. Chọn chuyên ngành hoặc hướng nghiên cứu, rồi dùng Cập nhật bảng tin để tìm bài mới.',
  feedDisciplinesHeading: 'Chuyên ngành STEM',
  feedTracksHeading: 'Chủ đề tiêu biểu',
  feedFollowingHeading: 'Đang theo dõi',
  feedCustomTopic: 'Chủ đề tùy chỉnh',
  feedManageTopics: 'Chỉnh chủ đề',
  feedHideTopics: 'Xong',
  feedFollowCurrent: 'Theo dõi từ khóa đang tìm',
  feedInspect: 'Xem chi tiết',
  feedLimitReached: 'Bạn có thể theo dõi tối đa 12 chủ đề cùng lúc. Bỏ theo dõi một mục để thêm mới.',
  followPlaceholder: 'Từ khóa hoặc mã chuyên ngành tùy chọn (vd: cs.RO, sparse autoencoders)',
  followedSearches: 'Chủ đề đang theo dõi',
  refreshFeed: 'Cập nhật bảng tin',
  unfollow: 'Bỏ theo dõi',
  dismiss: 'Ẩn',
  noResults: 'Không có kết quả',
  unavailable: 'Tạm không khả dụng',
  previewImport: 'Xem trước dữ liệu trình duyệt',
  importEligible: 'Nhập các phiên bản hợp lệ',
  importRetain: 'Bản gốc trên trình duyệt được giữ nguyên. Chỉ gửi mã bài báo và ngày lưu.',
  importHint: 'Đồng bộ các bài báo đã lưu cục bộ trên trình duyệt vào thư viện STEM.',
  tryExamples: 'Gợi ý:',
  openalexHint: 'Thông tin thư mục và đồ thị trích dẫn từ OpenAlex.',
  combinedHint: 'Xếp hạng kết hợp giữa bản tiền ấn arXiv và OpenAlex.',
  crossrefHint: 'Tra cứu trực tiếp ấn phẩm đã xuất bản bằng mã DOI qua Crossref.',
  hintArxiv: 'Tìm bản tiền ấn theo chủ đề, tiêu đề, tác giả hoặc mã arXiv. Bài đủ điều kiện có thể mở trong trình đọc và hỏi AI.',
  hintOpenalex: 'Khám phá bài báo từ nhiều tạp chí và chuyên ngành, kèm số lượt trích dẫn và bài liên quan. Mở nguồn gốc để xem toàn văn.',
  hintCombined: 'Tìm đồng thời bản tiền ấn arXiv và kho học thuật OpenAlex. Chọn nguồn này để mở rộng phạm vi trong cùng danh sách kết quả.',
  hintCrossref: 'Đã có DOI? Dán mã để tìm đúng bài báo, thông tin xuất bản, liên kết nguồn và trích dẫn có thể xuất.',
  hintSaved: 'Lưu từng phiên bản bài báo vào danh sách đọc đồng bộ. Dùng Phân loại để thêm bộ sưu tập, thẻ và trạng thái đọc.',
  hintFeed: 'Theo dõi chuyên ngành hoặc chủ đề, rồi cập nhật để tìm bài arXiv mới. Các chủ đề được giữ lại cho lần truy cập sau.',
  hintScopeAll: 'Tìm trong thông tin bài báo như tiêu đề, tóm tắt, tác giả và mã bài. Không tìm trong toàn văn bài báo.',
  hintScopeTitle: 'Chỉ tìm các từ nằm trong tiêu đề bài báo.',
  hintScopeAuthor: 'Tìm theo tên tác giả trên arXiv.',
  guideTitle: 'Cách chọn nguồn tìm kiếm & tiện ích',
  guideToggle: 'Hướng dẫn nguồn',
  guideSources: 'Nguồn tìm kiếm',
  guideTools: 'Tiện ích cá nhân',
  guideBackSearch: 'Quay lại tìm kiếm',
  sourceArxiv: 'arXiv',
  sourceOpenalex: 'OpenAlex',
  sourceCombined: 'arXiv + OpenAlex',
  sourceCrossref: 'Crossref DOI',
  sourceLabel: 'Nguồn',
  scopeLabel: 'Phạm vi',
  sortLabel: 'Sắp xếp',
  clearFilter: 'Xóa bộ lọc',
  closePanel: 'Đóng',
  moreAuthors: 'khác',
  statusRateLimited: 'đang giới hạn tần suất',
  statusBudgetExhausted: 'đã hết hạn mức ngày',
  statusUnavailable: 'tạm gián đoạn',
  statusNotFound: 'không tìm thấy',
  statusRestricted: 'bị giới hạn',
  statusUnsupported: 'chưa bật',
  errInvalidDoi: 'Vui lòng nhập mã DOI hợp lệ (vd: 10.1038/nature14539).',
  errNotFound: 'Không tìm thấy bản ghi khớp với mã này.',
  errRateLimited: 'Nguồn dữ liệu đang tạm giới hạn truy cập. Vui lòng thử lại sau giây lát.',
  errConflict: 'Mục này vừa được cập nhật ở phiên khác. Danh sách đã được làm mới.',
  errInvalidQuery: 'Hãy nhập từ khóa, mã arXiv hoặc chọn một lĩnh vực.',
  errOverviewUnavailable: 'Chưa thể tạo tổng quan AI lúc này. Vui lòng thử lại sau.',
  errGeneric: 'Không thể hoàn tất yêu cầu. Vui lòng thử lại.',
};

const FR: StemCopy = {
  ...EN,
  title: 'Explorer STEM',
  subtitle: 'Recherche arXiv sur 8 disciplines, graphe OpenAlex, DOI Crossref, bibliothèque et fil.',
  tabSearch: 'Recherche',
  tabSaved: 'Enregistrés',
  tabFeed: 'Fil · arXiv',
  allDisciplines: 'Toutes les disciplines',
  allGroups: 'Tous les domaines',
  placeholder: 'Titre, auteur, sujet ou ID arXiv (ex. 1706.03762)',
  doiPlaceholder: 'Coller un DOI (ex. 10.1038/nature14539)',
  search: 'Rechercher',
  resolveDoi: 'Résoudre DOI',
  searching: 'Recherche…',
  empty: 'Aucun résultat correspondant.',
  emptySaved: 'Aucune édition enregistrée pour le moment.',
  emptyFeed: 'Suivez une recherche arXiv pour construire votre fil privé.',
  partialPrefix: 'Certaines sources sont temporairement indisponibles',
  officialSource: 'Source officielle',
  openSource: 'Ouvrir la source',
  metadataOnly: 'Métadonnées seules',
  abstractLabel: 'Résumé',
  readerReady: 'Lecteur',
  read: 'Lire',
  savedEditions: 'Versions enregistrées',
  save: 'Enregistrer',
  saved: 'Enregistré',
  remove: 'Retirer',
  cite: 'Citer',
  copyCitation: 'Copier la citation',
  copyLink: 'Copier le lien',
  copyDoi: 'Copier le DOI',
  copied: 'Citation copiée',
  linkCopied: 'Lien copié',
  doiCopied: 'DOI copié',
  more: 'Voir plus',
  retry: 'Réessayer',
  showMoreAbstract: 'Afficher tout le résumé',
  showLessAbstract: 'Réduire',
  scopeAll: 'Tous les champs',
  scopeTitle: 'Titre',
  scopeAuthor: 'Auteur',
  sortRelevance: 'Pertinence',
  sortNewest: 'Plus récents',
  sortOldest: 'Plus anciens',
  collection: 'Collection',
  tags: 'Étiquettes séparées par des virgules',
  readingStatus: 'Statut de lecture',
  editLibraryMeta: 'Organiser',
  update: 'Enregistrer',
  cancel: 'Annuler',
  allCollections: 'Toutes les collections',
  allStatuses: 'Tous les statuts',
  statusUnread: 'Non lu',
  statusReading: 'En cours',
  statusCompleted: 'Terminé',
  statusArchived: 'Archivé',
  versions: 'Versions',
  references: 'Références',
  citedBy: 'Cité par',
  related: 'Connexes',
  linksAndReviews: 'Liens & avis',
  unverifiedLinks: 'Liens non vérifiés',
  unverifiedBadge: 'Non vérifié',
  sourceExcerpts: 'Extraits',
  aiOverview: 'Aperçu IA',
  aiOverviewNotice: 'Synthèse extractive basée uniquement sur le résumé public arXiv.',
  aiOverviewRun: 'Générer l’aperçu',
  aiOverviewMissing: 'Non mentionné dans le résumé',
  topicContribution: 'Contribution',
  topicMethod: 'Méthode',
  topicFindings: 'Résultats',
  topicLimitations: 'Limites',
  checkPublicDetails: 'Consulter les données publiques',
  license: 'Licence',
  followSearch: 'Suivre la recherche',
  refreshFeed: 'Actualiser le fil',
  unfollow: 'Ne plus suivre',
  dismiss: 'Masquer',
  noResults: 'Aucun résultat',
  unavailable: 'Indisponible',
  previewImport: 'Aperçu de l’import',
  importEligible: 'Importer les versions admissibles',
  importRetain: 'Les originaux sont conservés. Seuls les identifiants et dates sont transmis.',
  tryExamples: 'Exemples :',
  closePanel: 'Fermer',
  moreAuthors: 'autres',
};

const DE: StemCopy = {
  ...EN,
  title: 'STEM entdecken',
  subtitle: 'arXiv über 8 Fachgebiete, OpenAlex-Zitationsgraph, Crossref-DOI, Bibliothek und Feed.',
  tabSearch: 'Suche',
  tabSaved: 'Gespeichert',
  tabFeed: 'Feed · arXiv',
  allDisciplines: 'Alle Fachgebiete',
  allGroups: 'Alle Bereiche',
  placeholder: 'Titel, Autor, Thema oder arXiv-ID (z. B. 1706.03762)',
  doiPlaceholder: 'DOI einfügen (z. B. 10.1038/nature14539)',
  search: 'Suchen',
  resolveDoi: 'DOI prüfen',
  searching: 'Suche…',
  empty: 'Keine passenden Treffer gefunden.',
  emptySaved: 'Noch keine gespeicherten Ausgaben.',
  emptyFeed: 'Folgen Sie einer arXiv-Suche für Ihren privaten Feed.',
  partialPrefix: 'Einige Quellen sind vorübergehend nicht verfügbar',
  officialSource: 'Originalquelle',
  openSource: 'Quelle öffnen',
  metadataOnly: 'Nur Metadaten',
  abstractLabel: 'Kurzfassung',
  readerReady: 'Reader',
  read: 'Lesen',
  savedEditions: 'Gespeicherte Ausgaben',
  save: 'Speichern',
  saved: 'Gespeichert',
  remove: 'Entfernen',
  cite: 'Zitieren',
  copyCitation: 'Zitat kopieren',
  copyLink: 'Link kopieren',
  copyDoi: 'DOI kopieren',
  copied: 'Zitat kopiert',
  linkCopied: 'Link kopiert',
  doiCopied: 'DOI kopiert',
  more: 'Mehr laden',
  retry: 'Erneut versuchen',
  showMoreAbstract: 'Vollständige Kurzfassung',
  showLessAbstract: 'Weniger anzeigen',
  scopeAll: 'Alle Felder',
  scopeTitle: 'Titel',
  scopeAuthor: 'Autor',
  sortRelevance: 'Relevanz',
  sortNewest: 'Neueste',
  sortOldest: 'Älteste',
  collection: 'Sammlung',
  tags: 'Tags, durch Kommas getrennt',
  readingStatus: 'Lesestatus',
  editLibraryMeta: 'Ordnen',
  update: 'Aktualisieren',
  cancel: 'Abbrechen',
  allCollections: 'Alle Sammlungen',
  allStatuses: 'Alle Status',
  statusUnread: 'Ungelesen',
  statusReading: 'In Arbeit',
  statusCompleted: 'Gelesen',
  statusArchived: 'Archiviert',
  versions: 'Versionen',
  references: 'Referenzen',
  citedBy: 'Zitiert von',
  related: 'Ähnlich',
  linksAndReviews: 'Links & Reviews',
  unverifiedLinks: 'Ungeprüfte Links',
  unverifiedBadge: 'Ungeprüft',
  sourceExcerpts: 'Auszüge',
  aiOverview: 'KI-Überblick',
  aiOverviewNotice: 'Extraktive Zusammenfassung nur aus der öffentlichen arXiv-Kurzfassung.',
  aiOverviewRun: 'Überblick erstellen',
  aiOverviewMissing: 'In der Kurzfassung nicht angegeben',
  topicContribution: 'Beitrag',
  topicMethod: 'Methode',
  topicFindings: 'Ergebnisse',
  topicLimitations: 'Einschränkungen',
  checkPublicDetails: 'Öffentliche Details abrufen',
  license: 'Lizenz',
  followSearch: 'Suche folgen',
  refreshFeed: 'Feed aktualisieren',
  unfollow: 'Entfolgen',
  dismiss: 'Ausblenden',
  noResults: 'Keine Ergebnisse',
  unavailable: 'Nicht verfügbar',
  previewImport: 'Importvorschau',
  importEligible: 'Geeignete Versionen importieren',
  importRetain: 'Originale bleiben lokal. Nur Kennungen und Speicherdaten werden gesendet.',
  tryExamples: 'Beispiele:',
  closePanel: 'Schließen',
  moreAuthors: 'weitere',
};

const ES: StemCopy = {
  ...EN,
  title: 'Explorar STEM',
  subtitle: 'Busca en arXiv (8 disciplinas), grafo OpenAlex, DOI Crossref, biblioteca guardada y canal.',
  tabSearch: 'Buscar',
  tabSaved: 'Guardados',
  tabFeed: 'Canal · arXiv',
  allDisciplines: 'Todas las disciplinas',
  allGroups: 'Todas las áreas',
  placeholder: 'Título, autor, tema o ID de arXiv (ej. 1706.03762)',
  doiPlaceholder: 'Pega un DOI (ej. 10.1038/nature14539)',
  search: 'Buscar',
  resolveDoi: 'Resolver DOI',
  searching: 'Buscando…',
  empty: 'No se encontraron resultados.',
  emptySaved: 'Aún no tienes ediciones guardadas.',
  emptyFeed: 'Sigue una búsqueda de arXiv para crear tu canal privado.',
  partialPrefix: 'Algunas fuentes no están disponibles temporalmente',
  officialSource: 'Fuente oficial',
  openSource: 'Abrir fuente',
  metadataOnly: 'Solo metadatos',
  abstractLabel: 'Resumen',
  readerReady: 'Lector',
  read: 'Leer',
  savedEditions: 'Ediciones guardadas',
  save: 'Guardar',
  saved: 'Guardado',
  remove: 'Quitar',
  cite: 'Citar',
  copyCitation: 'Copiar cita',
  copyLink: 'Copiar enlace',
  copyDoi: 'Copiar DOI',
  copied: 'Cita copiada',
  linkCopied: 'Enlace copiado',
  doiCopied: 'DOI copiado',
  more: 'Cargar más',
  retry: 'Reintentar',
  showMoreAbstract: 'Ver resumen completo',
  showLessAbstract: 'Mostrar menos',
  scopeAll: 'Todos los campos',
  scopeTitle: 'Título',
  scopeAuthor: 'Autor',
  sortRelevance: 'Relevancia',
  sortNewest: 'Más recientes',
  sortOldest: 'Más antiguos',
  collection: 'Colección',
  tags: 'Etiquetas separadas por comas',
  readingStatus: 'Estado de lectura',
  editLibraryMeta: 'Organizar',
  update: 'Actualizar',
  cancel: 'Cancelar',
  allCollections: 'Todas las colecciones',
  allStatuses: 'Todos los estados',
  statusUnread: 'Sin leer',
  statusReading: 'Leyendo',
  statusCompleted: 'Terminado',
  statusArchived: 'Archivado',
  versions: 'Versiones',
  references: 'Referencias',
  citedBy: 'Citado por',
  related: 'Relacionados',
  linksAndReviews: 'Enlaces y reseñas',
  unverifiedLinks: 'Enlaces sin verificar',
  unverifiedBadge: 'Sin verificar',
  sourceExcerpts: 'Extractos',
  aiOverview: 'Resumen IA',
  aiOverviewNotice: 'Resumen extractivo usando solo el resumen público de arXiv.',
  aiOverviewRun: 'Generar resumen',
  aiOverviewMissing: 'No indicado en el resumen',
  topicContribution: 'Contribución',
  topicMethod: 'Método',
  topicFindings: 'Resultados',
  topicLimitations: 'Limitaciones',
  checkPublicDetails: 'Consultar datos públicos',
  license: 'Licencia',
  followSearch: 'Seguir búsqueda',
  refreshFeed: 'Actualizar canal',
  unfollow: 'Dejar de seguir',
  dismiss: 'Ocultar',
  noResults: 'Sin resultados',
  unavailable: 'No disponible',
  previewImport: 'Vista previa de importación',
  importEligible: 'Importar ediciones válidas',
  importRetain: 'Se conservan los originales locales. Solo se envían identificadores y fechas.',
  tryExamples: 'Prueba:',
  closePanel: 'Cerrar',
  moreAuthors: 'más',
};

const ZH: StemCopy = {
  ...EN,
  title: '探索 STEM',
  subtitle: '检索 arXiv 8 大学科、OpenAlex 引文网络、Crossref DOI、已保存版本与研究动态。',
  tabSearch: '搜索',
  tabSaved: '已保存',
  tabFeed: '动态 · arXiv',
  allDisciplines: '全部学科',
  allGroups: '全部领域',
  placeholder: '标题、作者、主题或 arXiv 编号（如 1706.03762）',
  doiPlaceholder: '粘贴 DOI（如 10.1038/nature14539）',
  search: '搜索',
  resolveDoi: '解析 DOI',
  searching: '正在搜索…',
  empty: '未找到匹配的文献。',
  emptySaved: '尚未保存任何版本。',
  emptyFeed: '关注 arXiv 搜索词以建立你的私人研究动态。',
  partialPrefix: '部分来源暂时不可用',
  officialSource: '官方来源',
  openSource: '打开来源',
  metadataOnly: '仅元数据',
  abstractLabel: '摘要',
  readerReady: '阅读器',
  read: '阅读',
  savedEditions: '已保存版本',
  save: '保存',
  saved: '已保存',
  remove: '移除',
  cite: '引用',
  copyCitation: '复制引用',
  copyLink: '复制链接',
  copyDoi: '复制 DOI',
  copied: '已复制引用',
  linkCopied: '已复制链接',
  doiCopied: '已复制 DOI',
  more: '加载更多',
  retry: '重试',
  showMoreAbstract: '展开全文摘要',
  showLessAbstract: '收起',
  scopeAll: '全部字段',
  scopeTitle: '标题',
  scopeAuthor: '作者',
  sortRelevance: '相关性',
  sortNewest: '最新',
  sortOldest: '最早',
  collection: '合集',
  tags: '标签，用逗号分隔',
  readingStatus: '阅读状态',
  editLibraryMeta: '整理',
  update: '更新',
  cancel: '取消',
  allCollections: '全部合集',
  allStatuses: '全部状态',
  statusUnread: '未读',
  statusReading: '在读',
  statusCompleted: '已读',
  statusArchived: '已归档',
  versions: '版本',
  references: '参考文献',
  citedBy: '被引用',
  related: '相关文献',
  linksAndReviews: '链接与评审',
  unverifiedLinks: '未验证链接',
  unverifiedBadge: '未验证',
  sourceExcerpts: '原文摘录',
  aiOverview: 'AI 概览',
  aiOverviewNotice: '仅基于公开 arXiv 摘要提取原句。',
  aiOverviewRun: '生成概览',
  aiOverviewMissing: '摘要中未明确提及',
  topicContribution: '贡献',
  topicMethod: '方法',
  topicFindings: '结果',
  topicLimitations: '局限',
  checkPublicDetails: '查看公开信息',
  license: '许可证',
  followSearch: '关注搜索',
  refreshFeed: '刷新动态',
  unfollow: '取消关注',
  dismiss: '隐藏',
  noResults: '暂无结果',
  unavailable: '暂不可用',
  previewImport: '预览浏览器导入',
  importEligible: '导入符合条件的版本',
  importRetain: '保留本地原件。仅发送标识符和保存日期。',
  tryExamples: '示例：',
  closePanel: '关闭',
  moreAuthors: '位作者',
};

const COPY: Record<Locale, StemCopy> = { en: EN, vi: VI, fr: FR, de: DE, es: ES, zh: ZH };

export function getStemCopy(locale: Locale): StemCopy {
  return COPY[locale] ?? EN;
}

const GROUP_LABELS: Record<string, Record<Locale, string>> = {
  'Computer Science': {
    en: 'Computer Science',
    vi: 'Khoa học máy tính',
    fr: 'Informatique',
    de: 'Informatik',
    es: 'Informática',
    zh: '计算机科学',
  },
  Mathematics: {
    en: 'Mathematics',
    vi: 'Toán học',
    fr: 'Mathématiques',
    de: 'Mathematik',
    es: 'Matemáticas',
    zh: '数学',
  },
  Physics: {
    en: 'Physics',
    vi: 'Vật lý',
    fr: 'Physique',
    de: 'Physik',
    es: 'Física',
    zh: '物理学',
  },
  Statistics: {
    en: 'Statistics',
    vi: 'Thống kê',
    fr: 'Statistiques',
    de: 'Statistik',
    es: 'Estadística',
    zh: '统计学',
  },
  'Electrical Engineering and Systems Science': {
    en: 'EE & Systems',
    vi: 'Kỹ thuật điện & Hệ thống',
    fr: 'Génie électrique',
    de: 'Elektrotechnik',
    es: 'Ing. Eléctrica',
    zh: '电子工程与系统',
  },
  'Quantitative Biology': {
    en: 'Quant Biology',
    vi: 'Sinh học định lượng',
    fr: 'Biologie quant.',
    de: 'Quant. Biologie',
    es: 'Biología cuant.',
    zh: '定量生物学',
  },
  'Quantitative Finance': {
    en: 'Quant Finance',
    vi: 'Tài chính định lượng',
    fr: 'Finance quant.',
    de: 'Quant. Finanz.',
    es: 'Finanzas cuant.',
    zh: '定量金融',
  },
  Economics: {
    en: 'Economics',
    vi: 'Kinh tế học',
    fr: 'Économie',
    de: 'Wirtschaft',
    es: 'Economía',
    zh: '经济学',
  },
};

export function localizeStemGroup(group: string, locale: Locale): string {
  return GROUP_LABELS[group]?.[locale] ?? group;
}

export function formatSourceStatus(status: string, copy: StemCopy): string {
  switch (status) {
    case 'rate_limited':
      return copy.statusRateLimited;
    case 'budget_exhausted':
      return copy.statusBudgetExhausted;
    case 'not_found':
      return copy.statusNotFound;
    case 'restricted':
      return copy.statusRestricted;
    case 'unsupported':
      return copy.statusUnsupported;
    default:
      return copy.statusUnavailable;
  }
}

export function formatStemError(err: unknown, copy: StemCopy): string {
  const detail =
    err && typeof err === 'object' && 'detail' in err && typeof (err as { detail: unknown }).detail === 'string'
      ? (err as { detail: string }).detail
      : err instanceof Error
        ? err.message
        : '';
  const status =
    err && typeof err === 'object' && 'status' in err && typeof (err as { status: unknown }).status === 'number'
      ? (err as { status: number }).status
      : 0;

  if (detail === 'invalid_doi') return copy.errInvalidDoi;
  if (detail === 'not_found' || status === 404) return copy.errNotFound;
  if (/credit|quota|usage & billing/i.test(detail)) return detail;
  if (detail === 'rate_limited' || detail === 'overview_daily_limit' || detail === 'metadata_daily_limit' || status === 429) {
    return copy.errRateLimited;
  }
  if (detail === 'revision_conflict' || detail === 'operation_conflict' || status === 409) {
    return copy.errConflict;
  }
  if (detail === 'invalid_query' || detail === 'unsupported_filter' || status === 422) {
    return copy.errInvalidQuery;
  }
  if (detail === 'overview_unavailable' || detail === 'invalid_evidence') {
    return copy.errOverviewUnavailable;
  }
  return copy.errGeneric;
}
