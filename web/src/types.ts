export interface Category {
  id: string;
  name: string;
  group: string;
}

export interface FieldsResponse {
  fields: Category[];
  source: string;
}

export interface Paper {
  id: string;
  title: string;
  authors: string[];
  abstract: string;
  published: string;
  updated: string | null;
  categories: string[];
  primary_category: string;
  html_url: string;
  abstract_url: string;
}

export type CacheStatus = 'live' | 'cached' | 'stale';

export interface HtmlCheckSummary {
  verified_count: number;
  unavailable_count: number;
  failed_count: number;
  failed_ids: string[];
}

export interface RecheckResponse {
  papers: Paper[];
  unavailable_ids: string[];
  failed_ids: string[];
  checked_at: string;
}

export interface PapersResponse {
  papers: Paper[];
  next_cursor: string | null;
  has_more: boolean;
  total_candidates: number | null;
  scanned: number;
  source: string;
  fetched_at: string;
  cache_status: CacheStatus;
  warnings: string[];
  html_checks?: HtmlCheckSummary;
}

export type SortOption = 'newest' | 'oldest' | 'relevance';
export type ViewMode = 'grid' | 'list';
export type NavTab = 'discover' | 'library' | 'history' | 'notes';
export type ThemeMode = 'light' | 'dark';
export type DatePreset = 'all' | '7d' | '30d' | '90d' | 'year' | 'custom';

export interface SavedPaper {
  paper: Paper;
  savedAt: string;
}

export interface CatalogQueryState {
  q: string;
  fields: string[];
  sort: SortOption;
  dateFrom: string;
  dateTo: string;
}

export interface ReaderPassage {
  anchor: string;
  artifact_hash: string;
  parser: string;
  span_hash: string;
}

export interface ResearchWorkSummary {
  cited_by_count?: number | null;
  updated_date?: string | null;
  work_id: string;
  title: string;
  authors: string[];
  published: string | null;
  abstract: string | null;
  categories: string[];
  version: {
    id: string;
    kind: string;
    external_id: string;
    source_link: {url: string};
    html: {url: string} | null;
  };
  record: {source: string; ids: Record<string,string>};
  access: Record<string,{outcome: string}>;
}
