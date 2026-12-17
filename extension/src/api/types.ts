import type { AnswerKind, VerificationState } from './research-evidence';
import type { ResearchPhase, ResearchStep } from './research-progress';

/**
 * Define HTTP data shared by the side panel and FastAPI.
 *
 * Describe requests and responses for session, ingest, paper status,
 * retrieve, agent runs, cancellation, and deletion according to backend
 * schemas. Preserve evidence IDs, source locations, index status, answer
 * mode, and model metadata.
 */

export interface SourceLocation {
  element_id?: string;
  selector?: string;
  xpath?: string;
  dataset_name?: string;
  paragraph_index?: number;
  figure_label?: string;
  image_urls?: string[];
}

export interface CreditQuotaWindow {
  limit: number;
  used?: number;
  held?: number;
  remaining: number;
  reset_at?: number | null;
  next_recovery_at?: number | null;
  unlimited?: boolean;
}

export interface CreditLotSummary {
  lot_id: string;
  source_type?: string;
  granted_credits: number;
  remaining_credits: number;
  reserved_credits?: number;
  expires_at: number | null;
}

export interface CreditSummary {
  balance_credits?: number;
  available_credits: number;
  held_credits?: number;
  is_unlimited?: boolean;
  plan?: {
    plan?: string;
    expires_at?: number | null;
    unlimited?: boolean;
  };
  quotas?: {
    '5h'?: CreditQuotaWindow;
    '7d'?: CreditQuotaWindow;
  };
  lots?: CreditLotSummary[];
}

export interface AccountProfile {
  verified_email?: string;
  owner_id: string;
  name: string;
  research_area: string;
  nationality: string;
  memory_enabled: boolean;
  onboarded: boolean;
  role?: 'user' | 'admin' | 'super_admin';
  identities: {provider: 'google' | 'github'; display_name: string}[];
  auth_providers: {google: boolean; github: boolean};
}

export interface ResearchMemory {
  memory_id: string;
  kind: string;
  text: string;
  source_label: string;
  source_url?: string;
  updated_at: string;
}

export interface ChatSummary {
  chat_id: string;
  paper_id: string;
  title: string;
  paper_title: string;
  canonical_url: string;
  updated_at: string;
  turns: number;
}

export interface SavedConversation {
  budget: ChatBudget;
  messages: import('../sidepanel/useAgentRun').ChatMessage[];
  canonical_url: string;
  paper_id: string;
  active_run_id?: string|null;
}

export interface SectionInput {
  id: string;
  heading: string;
  path: string;
  order: number;
  section_type?: string;
}

export interface ParagraphInput {
  id: string;
  section_id: string;
  section_path: string;
  order: number;
  text: string;
  locator?: SourceLocation;
  fingerprint?: string;
  has_math?: boolean;
  has_table?: boolean;
}

export interface PaperIngestRequest {
  title: string;
  arxiv_id: string;
  version: string;
  canonical_url: string;
  parser_version: string;
  sections: SectionInput[];
  paragraphs: ParagraphInput[];
}

export interface PaperIngestResponse {
  paper_id: string;
  index_status: string;
  lexical_ready: boolean;
  semantic_ready: boolean;
  content_hash: string;
}

export interface AnswerBlock {
  kind?: AnswerKind;
  text: string;
  evidence_ids: string[];
}

export interface PaperStatusResponse {
  paper_id: string;
  title: string;
  arxiv_id: string;
  version: string;
  lexical_ready: boolean;
  semantic_ready: boolean;
  indexing_error?: string | null;
}

export interface RetrieveRequest {
  request_id: string;
  paper_id: string;
  question: string;
  top_k?: number;
  mode?: string;
}

export interface EvidenceItem {
  passage_id: string;
  parent_passage_id: string;
  rank: number;
  score: number;
  section_heading: string;
  section_path: string;
  text: string;
  locator: SourceLocation;
  contributing_chunks?: string[];
  fingerprint?: string;
  section_id?: string;
  paper_id?: string;
  source_type?: 'paper' | 'external' | 'comparison' | 'calculation' | 'attachment';
  source_title?: string;
  source_url?: string;
}

export interface EvidenceResult {
  request_id: string;
  paper_id: string;
  status: string;
  retrieval_mode: string;
  fallback_reason?: string | null;
  evidence: EvidenceItem[];
}

export interface QuotaRemaining {
  new_indexes: number | null;
  agent_turns: number | null;
  semantic_retrievals: number | null;
}

export const CHAT_TOKEN_LIMIT = 500_000;

export type ResearchLevel = 'low' | 'medium' | 'high';

export interface ChatBudget {
  chat_id?: string | null;
  tokens_used: number;
  token_limit: number;
  usage_estimated: boolean;
  chat_exhausted: boolean;
}

export interface AgentRunRequest {
  request_id: string;
  paper_id: string;
  question: string;
  history?: Array<{ role: string; content: string }>;
  mode?: string;
  level?: ResearchLevel;
  chat_id?: string;
  images?: Array<{ name: string; data_url: string }>;
  deep_research?: boolean;
  comparison_paper_ids?: string[];
}

export interface GroundingSummary {
  schema_version: '1';
  method_id: 'B0' | 'B1' | 'B2' | 'P1';
  verification_state: VerificationState;
  verification_scope?: 'citation_binding' | 'claim_audit' | null;
  deep_research?: boolean;
  reasoning_active?: boolean;
  reasoning_tokens?: number;
  answer_outcome: 'answered' | 'partial' | 'abstained' | null;
  stop_reason: string;
  recovery_rounds: number;
  retrieval_rounds: number;
  correction_count: number;
  missing_aspects: string[];
}

export interface AgentRunResponse extends Partial<ChatBudget> {
  run_id: string;
  paper_id: string;
  status: import('./run-status').RunStatus;
  deep_research?: boolean;
  step_progress?: ResearchStep[] | null;
  retrieval_mode?: string | null;
  retrieval_fallback_reason?: string | null;
  answering_metadata?: GroundingSummary | null;
  serving_model?: string | null;
  fallback_reason?: string | null;
  answer_blocks?: AnswerBlock[] | null;
  evidence?: EvidenceItem[] | null;
  limitations?: string | null;
  follow_ups?: string[];
  error_message?: string | null;
  user_feedback?: 'like' | 'dislike' | null;
}

export { isTerminalRunStatus } from './run-status';

export interface AgentRunEvent extends Partial<ChatBudget> {
  type: 'status' | 'activity' | 'acknowledgment' | 'reasoning_summary' | 'evidence_verification' | 'answer_streaming' | 'completion' | 'answer_block' | 'evidence' | 'delta' | 'done' | 'error';
  event_type?: import('./research-progress').ResearchEventType;
  started_ms?: number | null;
  elapsed_ms?: number | null;
  duration_ms?: number | null;
  status?: AgentRunResponse['status'];
  state?: string;
  message?: string;
  phase?: ResearchPhase | null;
  operation_id?: string | null;
  step_progress?: ResearchStep[] | null;
  index?: number;
  block?: AnswerBlock;
  verified?: boolean;
  answer_blocks?: AnswerBlock[];
  evidence?: EvidenceItem[];
  delta?: string;
  text?: string;
  answering_metadata?: GroundingSummary | null;
  serving_model?: string | null;
  fallback_reason?: string | null;
  limitations?: string | null;
  follow_ups?: string[];
  error?: string;
  error_message?: string | null;
}

export interface SessionResponse {
  user_id: string;
  quota_remaining: QuotaRemaining;
}
