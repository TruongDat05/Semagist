import {waitForRunSlot} from '../../extension/src/api/run-queue.ts';
import {validateImageRequest, type ImageInput} from '../../extension/src/api/image-input.ts';
import type { Paper, ReaderPassage } from './types';
import { apiUrl } from './environment.ts';
import { getAccountToken, notifySessionExpired } from './account-api.ts';
import { activityStep, isResearchEvent, isApprovedAnswerBlock, type ResearchPhase, type ResearchStep, type ResearchEventType } from '../../extension/src/api/research-progress.ts';
import type { AnswerKind, VerificationState } from '../../extension/src/api/research-evidence';
import { isTerminalRunStatus } from '../../extension/src/api/run-status.ts';

export interface ReaderDocument {
  paper: Paper;
  content_html: string;
  license_url?: string | null;
  ai_allowed?: boolean;
  sections: { id: string; heading: string }[];
  ingest: Record<string, unknown>;
  fetched_at: string;
  cache_status: 'live' | 'cached' | 'stale';
}

export interface Evidence {
  passage_id: string;
  parent_passage_id: string;
  text: string;
  section_heading: string;
  section_path: string;
  locator: { element_id?: string; xpath?: string; paragraph_index?: number | null };
  section_id?: string | null;
  paper_id?: string;
  source_type?: 'paper' | 'external' | 'comparison' | 'calculation' | 'attachment';
  source_title?: string;
  source_url?: string;
}

interface EvidenceCheck { verification_state: VerificationState; verification_scope?: 'citation_binding' | 'claim_audit' | null; deep_research?: boolean; reasoning_active?: boolean; reasoning_tokens?: number }

export function stripControlTags(text: string): string {
  return (text || '')
    .replace(/<(?:answer_meta|follow_ups)>[\s\S]*$/g, '')
    .replace(/<(?:a(?:n(?:s(?:w(?:e(?:r(?:_(?:m(?:e(?:t(?:a)?)?)?)?)?)?)?)?)?)?|f(?:o(?:l(?:l(?:o(?:w(?:_(?:u(?:p(?:s)?)?)?)?)?)?)?)?)?)?$/g, '');
}

export interface ResearchRun {
  run_id: string;
  status: import('../../extension/src/api/run-status').RunStatus;
  answer_blocks: { text: string; evidence_ids: string[]; kind?: AnswerKind }[] | null;
  streaming_text?: string;
  evidence: Evidence[] | null;
  chat_id?: string | null;
  error_message?: string | null;
  limitations?: string | null;
  follow_ups?: string[];
  step_progress?: ResearchStep[] | null;
  answering_metadata?: EvidenceCheck | null;
  deep_research?: boolean;
  chat_exhausted?: boolean;
  tokens_used?: number;
  token_limit?: number;
  usage_estimated?: boolean;
  user_feedback?: 'like' | 'dislike' | null;
}

async function json<T>(path: string, options: RequestInit = {}, authToken?: string | null): Promise<T> {
  const response = await fetch(apiUrl('/api/v1' + path), options);
  if (!response.ok) {
    if (response.status === 401) notifySessionExpired(authToken);
    let detail = `Request failed (${response.status}). Please retry.`;
    try {
      const body = await response.json();
      if (typeof body.detail === 'string') detail = body.detail;
      else if (body.detail && typeof body.detail === 'object' && typeof body.detail.message === 'string') {
        detail = body.detail.message;
      }
    } catch { /* Keep a useful message for non-JSON gateway failures. */ }
    const error = new Error(detail) as Error & { status?: number; retrySeconds?: number };
    if (response.status === 429) error.retrySeconds = Number(response.headers?.get('Retry-After'));
    error.status = response.status;
    throw error;
  }
  return response.json() as Promise<T>;
}

async function session(): Promise<string> {
  const token = await getAccountToken();
  if (!token) throw new Error('Sign in to continue reading.');
  return token;
}

async function authenticated<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal, expectedToken?: string): Promise<T> {
  const authToken = await session();
  if (expectedToken && authToken !== expectedToken) throw new Error('Session changed. Submit the question again.');
  return json<T>(path, {
    method, signal,
    headers: { Authorization: `Bearer ${authToken}`, 'Content-Type': 'application/json' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  }, authToken);
}

// A matching paragraph ID alone is insufficient after an HTML or parser change.
export async function matchesPassage(doc: ReaderDocument, passage: ReaderPassage): Promise<boolean> {
  const { paragraphs, parser_version } = doc.ingest;
  if (parser_version !== passage.parser || !Array.isArray(paragraphs)) return false;
  const matches = paragraphs.filter((p) => p.id === passage.anchor);
  if (matches.length !== 1 || matches[0].fingerprint !== passage.span_hash) return false;
  const bytes = new TextEncoder().encode(doc.content_html);
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  return Array.from(digest, b => b.toString(16).padStart(2, '0')).join('') === passage.artifact_hash;
}

export function fetchReader(id: string, signal: AbortSignal): Promise<ReaderDocument> {
  return authenticated(`/catalog/papers/${encodeURIComponent(id)}/reader`, 'GET', undefined, signal);
}

const ingestedPaperIds = new WeakMap<object, Map<string, string>>();

async function ensureIngestedPaperId(document: ReaderDocument, owner: string, signal: AbortSignal, force = false): Promise<string> {
  const key = document.ingest;
  let byOwner = ingestedPaperIds.get(key);
  if (!force) {
    const cached = byOwner?.get(owner);
    if (cached) return cached;
  }
  const ingested = await authenticated<{ paper_id: string }>('/papers/ingest', 'POST', document.ingest, signal, owner);
  if (!byOwner) {
    byOwner = new Map<string, string>();
    ingestedPaperIds.set(key, byOwner);
  }
  byOwner.set(owner, ingested.paper_id);
  return ingested.paper_id;
}

export async function startResearch(document: ReaderDocument, question: string, chatId: string | null,
                                    signal: AbortSignal, attachedPapers: string[] = [],
                                    deepResearch = false, images: ImageInput[] = [], onQueued?: () => void, onSending?: () => void): Promise<ResearchRun> {
  const owner = await session();
  const buildPayload = (paperId: string) => ({
    request_id: crypto.randomUUID(), paper_id: paperId, question,
    ...(attachedPapers.length ? {comparison_paper_ids: attachedPapers} : {}),
    ...(chatId ? {chat_id: chatId} : {}),
    ...(deepResearch ? {deep_research: true} : {}),
    ...(images.length ? {images} : {}),
  });
  let paperId = await ensureIngestedPaperId(document, owner, signal);
  signal.throwIfAborted();
  let payload = buildPayload(paperId);
  validateImageRequest(payload);
  try {
    return await waitForRunSlot(() => { onSending?.(); return authenticated<ResearchRun>('/agent/runs', 'POST', payload, signal, owner); }, signal, onQueued);
  } catch (error) {
    const status = (error as Error & { status?: number })?.status;
    const message = error instanceof Error ? error.message : String(error);
    if ((status === 404 || status === 409) && /paper (?:not found|is not ready)/i.test(message)) {
      ingestedPaperIds.get(document.ingest)?.delete(owner);
      paperId = await ensureIngestedPaperId(document, owner, signal, true);
      signal.throwIfAborted();
      payload = buildPayload(paperId);
      validateImageRequest(payload);
      return await waitForRunSlot(() => { onSending?.(); return authenticated<ResearchRun>('/agent/runs', 'POST', payload, signal, owner); }, signal, onQueued);
    }
    throw error;
  }
}

export function fetchRun(id: string, signal: AbortSignal): Promise<ResearchRun> {
  return authenticated(`/agent/runs/${encodeURIComponent(id)}`, 'GET', undefined, signal);
}

export function cancelResearch(id: string): Promise<ResearchRun> {
  return authenticated(`/agent/runs/${encodeURIComponent(id)}/cancel`, 'POST');
}

export async function fetchArxivFigureBlob(url: string): Promise<Blob> {
  const token = await session();
  const response = await fetch(apiUrl(`/api/v1/catalog/figure-image?url=${encodeURIComponent(url)}`), {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  });
  if (!response.ok) {
    throw new Error(`Could not load figure image (HTTP ${response.status}).`);
  }
  return response.blob();
}

/** Stream actual agent phases, evidence, and progressive response deltas; fetch canonical result on completion.
 * The caller retains polling as a fallback for proxies without SSE support.
 */
export async function streamResearch(
  id: string,
  signal: AbortSignal,
  onActivity: (step: ResearchStep) => void,
  onAnswerBlock?: (index: number, block: NonNullable<ResearchRun['answer_blocks']>[number], evidence: Evidence[]) => void,
  onDelta?: (delta: string, text: string) => void,
  onEvidence?: (evidence: Evidence[]) => void,
): Promise<ResearchRun> {
  const controller = new AbortController();
  const abort = () => controller.abort(signal.reason);
  signal.throwIfAborted();
  signal.addEventListener('abort', abort, { once: true });
  let timer = window.setTimeout(() => controller.abort(), 20000);
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  try {
    const response = await fetch(apiUrl(`/api/v1/agent/runs/${encodeURIComponent(id)}/events`), {
      headers: { Accept: 'text/event-stream', Authorization: `Bearer ${await session()}` }, signal: controller.signal,
    });
    if (!response.ok || !response.body) throw new Error('Progress streaming unavailable');
    reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const { done, value } = await reader.read();
      clearTimeout(timer);
      timer = window.setTimeout(() => controller.abort(), 20000);
      buffer += decoder.decode(value, { stream: !done });
      if (buffer.length > 4 * 1024 * 1024) throw new Error('Progress stream exceeded its limit');
      const lines = buffer.split('\n'); buffer = lines.pop() ?? '';
      if (done && buffer) { lines.push(buffer); buffer = ''; }
      for (const line of lines) {
        if (!line.startsWith('data:')) continue;
        let event: {
          type: string; status?: ResearchRun['status']; state?: string; message?: string;
          phase?: ResearchPhase; operation_id?: string; index?: number; verified?: boolean;
          block?: NonNullable<ResearchRun['answer_blocks']>[number]; evidence?: Evidence[];
          delta?: string; text?: string;
          event_type?: ResearchEventType; started_ms?: number; elapsed_ms?: number; duration_ms?: number;
        };
        try { event = JSON.parse(line.slice(5)); }
        catch { continue; }
        if (isResearchEvent(event)) onActivity(activityStep(event));
        if (event.type === 'evidence' && Array.isArray(event.evidence)) onEvidence?.(event.evidence);
        if (event.type === 'delta' && (event.delta || event.text)) {
          onDelta?.(stripControlTags(event.delta || ''), stripControlTags(event.text || ''));
        }
        if (event.type === 'answer_block' && isApprovedAnswerBlock(event)) {
          onAnswerBlock?.(event.index, event.block, event.evidence || []);
        }
        if (event.type === 'done' || event.type === 'error' || isTerminalRunStatus(event.status || '')) return await fetchRun(id, signal);
      }
      if (done) return await fetchRun(id, signal);
    }
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', abort);
    controller.abort();
    await reader?.cancel().catch(() => {});
    reader?.releaseLock();
  }
}

export interface ConversationSummary {
  chat_id: string; paper_id: string; paper_title: string; canonical_url: string;
  arxiv_id?: string; version?: string; created_at: string; updated_at: string; turns: number; title: string;
}
export interface ConversationDetail {
  budget: Pick<ResearchRun, 'chat_id' | 'tokens_used' | 'token_limit' | 'usage_estimated' | 'chat_exhausted'>;
  paper_id: string; canonical_url: string; active_run_id: string | null;
  messages: { id: string; role: 'user' | 'assistant'; content?: string; status?: ResearchRun['status'];
    attachments?: {name:string;dataUrl?:string}[]; answerBlocks?: ResearchRun['answer_blocks']; evidence?: Evidence[]; followUps?: string[];
    limitations?: string; error?: string; servingModel?: string; stepProgress?: ResearchStep[]; answeringMetadata?: EvidenceCheck; userFeedback?: 'like' | 'dislike' | null; researchOptions?: {comparison_paper_ids?: string[]; deep_research?: boolean} }[];
}
export function fetchConversations(signal: AbortSignal): Promise<ConversationSummary[]> {
  return authenticated('/account/chats', 'GET', undefined, signal);
}
export function fetchConversation(id: string, signal: AbortSignal): Promise<ConversationDetail> {
  return authenticated(`/account/chats/${encodeURIComponent(id)}`, 'GET', undefined, signal);
}
export function deleteConversation(id: string, signal?: AbortSignal): Promise<{ status: string }> {
  return authenticated(`/account/chats/${encodeURIComponent(id)}`, 'DELETE', undefined, signal);
}

/**
 * Remove any cached Reader draft/URL/in-memory conversation state matching a deleted chat ID
 * so reopening the paper cannot resurrect a deleted conversation.
 */
export function clearCachedConversationState(chatId: string): void {
  if (!chatId || typeof window === 'undefined') return;
  try {
    const store = window.sessionStorage;
    if (store && typeof store.length === 'number' && typeof store.key === 'function') {
      const matchingKeys: string[] = [];
      const suffix = `:${chatId}`;
      for (let i = 0; i < store.length; i += 1) {
        const key = store.key(i);
        if (key && key.startsWith('semagist_question_v1:') && key.endsWith(suffix)) {
          matchingKeys.push(key);
        }
      }
      for (const key of matchingKeys) {
        store.removeItem(key);
      }
    }
  } catch { /* Storage cleanup is best-effort when browser storage is restricted. */ }
  try {
    const search = window.location?.search ?? '';
    if (search) {
      const params = new URLSearchParams(search);
      if (params.get('chat') === chatId) {
        params.delete('chat');
        const nextQs = params.toString();
        const pathname = window.location?.pathname ?? '';
        const hash = window.location?.hash ?? '';
        window.history?.replaceState?.(null, '', `${pathname}${nextQs ? `?${nextQs}` : ''}${hash}`);
      }
    }
  } catch { /* Ignore URL cleanup errors in constrained environments. */ }
  try {
    if (typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
      window.dispatchEvent(new CustomEvent('semagist-chat-deleted', { detail: { chatId } }));
    }
  } catch { /* Ignore event dispatch errors in minimal test shims. */ }
}

export interface ConversationTurn { question: string; result: ResearchRun; images?: ImageInput[] }
export function conversationTurns(detail: ConversationDetail): ConversationTurn[] {
  const turns: ConversationTurn[] = [];
  for (const message of detail.messages) {
    if (message.role !== 'user') continue;
    const runId = message.id.replace(/_q$/, '');
    const answer = detail.messages.find(item => item.id === runId + '_a' && item.role === 'assistant');
    if (!answer) continue;
    turns.push({ question: message.content || '', images:message.attachments?.filter(i=>i.dataUrl).map(i=>({name:i.name,data_url:i.dataUrl!})), result: {
      run_id: runId, status: answer.status || 'completed', answer_blocks: answer.answerBlocks || [],
      evidence: answer.evidence || [], follow_ups: answer.followUps || [], limitations: answer.limitations,
      error_message: answer.error, step_progress: answer.stepProgress,
      answering_metadata: answer.answeringMetadata,
      user_feedback: answer.userFeedback ?? null,
      deep_research: Boolean(answer.researchOptions?.deep_research ?? answer.answeringMetadata?.deep_research),
      ...detail.budget,
    } });
  }
  return turns;
}
export function branchConversation(id: string, beforeRunId: string, signal: AbortSignal): Promise<{chat_id: string}> {
  return authenticated(`/account/chats/${encodeURIComponent(id)}/branch`, 'POST', {before_run_id: beforeRunId}, signal);
}

export function submitRunFeedback(
  runId: string,
  vote: 'like' | 'dislike' | null,
  comment = '',
): Promise<{ run_id: string; vote: 'like' | 'dislike' | null }> {
  return authenticated(`/agent/runs/${encodeURIComponent(runId)}/feedback`, 'POST', { vote, comment });
}
