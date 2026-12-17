import {waitForRunSlot, RUN_BUSY_MESSAGE} from './run-queue';
import { backendOrigin } from './environment';
import {validateImageRequest} from './image-input';
/**
 * Send HTTP requests from the side panel to FastAPI.
 *
 * Use the backend origin for the current build and the current session
 * token. Support aborting fetches and reuse request_id when retrying the
 * same operation.
 *
 * Normalize offline, authentication, quota, and provider errors for display
 * in the UI.
 */

import { readAccountToken, accountKey, ACCOUNT_KEY } from './account-session';
import {
  SessionResponse,
  PaperIngestRequest,
  PaperIngestResponse,
  PaperStatusResponse,
  RetrieveRequest,
  EvidenceResult,
  AgentRunRequest,
  AgentRunResponse,
  AccountProfile, ResearchMemory, ChatSummary, SavedConversation, CreditSummary,
} from './types';
import type {
  NotebookBlock,
  NotebookDocument,
  NotebookSummary,
} from '../sidepanel/notebook/notebook-model';

export interface ApiClientOptions {
  baseUrl?: string;
  token?: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public retrySeconds = 5
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export class ApiClient {
  private baseUrl: string;
  private token: string;
  private managedSession: boolean;
  get sessionStorageKey(): string { return `semagist_session:${this.baseUrl}`; }

  private async ensureSession(): Promise<void> {
    if (!this.managedSession && this.token) return;
    const token = await readAccountToken(this.baseUrl);
    if (!token) {
      this.token = '';
      throw new ApiError(401, 'UNAUTHORIZED', 'Sign in to your verified Semagist account in the workspace.');
    }
    this.token = token;
  }

  constructor(options: ApiClientOptions = {}) {
    this.baseUrl = (options.baseUrl || backendOrigin).replace(/\/+$/, '');
    this.token = options.token || '';
    this.managedSession = !options.token;
  }

  setToken(token: string): void {
    this.token = token;
  }

  async signOut(): Promise<void> {
    await this.request('/api/v1/auth/signout', { method: 'POST' });
    this.token = '';
    await chrome.storage.local.remove([accountKey(this.baseUrl), ACCOUNT_KEY, this.sessionStorageKey]);
    await chrome.storage.session?.remove('semagist_active_agent_run');
  }

  getAccount(): Promise<AccountProfile> { return this.request('/api/v1/account'); }
  getCredits(): Promise<CreditSummary> { return this.request('/api/v1/credits'); }
  getNotebooks(): Promise<NotebookSummary[]> { return this.request('/api/v1/notebooks'); }
  getNotebook(paperKey: string): Promise<NotebookDocument> {
    return this.request(`/api/v1/notebooks/${encodeURIComponent(paperKey)}`);
  }
  saveNotebook(
    paperKey: string,
    payload: { paper_title?: string; canonical_url?: string; blocks: NotebookBlock[] }
  ): Promise<NotebookDocument> {
    return this.request(`/api/v1/notebooks/${encodeURIComponent(paperKey)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  }
  deleteNotebook(paperKey: string): Promise<{ status: string; paper_key: string }> {
    return this.request(`/api/v1/notebooks/${encodeURIComponent(paperKey)}`, {
      method: 'DELETE',
    });
  }
  updateProfile(value: Pick<AccountProfile,'name'|'research_area'|'nationality'|'memory_enabled'>): Promise<AccountProfile> {
    return this.request('/api/v1/account/profile',{method:'PUT',body:JSON.stringify(value)});
  }
  getMemories(): Promise<ResearchMemory[]> { return this.request('/api/v1/account/memories'); }
  addMemory(text: string): Promise<unknown> {
    return this.request('/api/v1/account/memories',{method:'POST',body:JSON.stringify({text})});
  }
  updateMemory(id: string,text: string): Promise<unknown> {
    return this.request(`/api/v1/account/memories/${encodeURIComponent(id)}`,{method:'PUT',body:JSON.stringify({text})});
  }
  deleteMemory(id: string): Promise<unknown> {
    return this.request(`/api/v1/account/memories/${encodeURIComponent(id)}`,{method:'DELETE'});
  }
  getChats(query = ''): Promise<ChatSummary[]> { return this.request('/api/v1/account/chats?q='+encodeURIComponent(query)); }
  getConversation(id: string): Promise<SavedConversation> { return this.request('/api/v1/account/chats/'+encodeURIComponent(id)); }
  deleteConversation(id: string): Promise<unknown> { return this.request('/api/v1/account/chats/'+encodeURIComponent(id),{method:'DELETE'}); }
  submitRunFeedback(runId: string, vote: 'like' | 'dislike' | null, comment = ''): Promise<{ run_id: string; vote: 'like' | 'dislike' | null }> {
    return this.request(`/api/v1/agent/runs/${encodeURIComponent(runId)}/feedback`, {
      method: 'POST',
      body: JSON.stringify({ vote, comment }),
    });
  }

  private async request<T>(
    endpoint: string,
    options: RequestInit = {},
    expectedToken?: string
  ): Promise<T> {
    await this.ensureSession();
    if (expectedToken && this.token !== expectedToken) {
      throw new ApiError(401, 'SESSION_CHANGED', 'Session changed. Submit the question again.');
    }
    const url = `${this.baseUrl}${endpoint.startsWith('/') ? endpoint : `/${endpoint}`}`;
    const headers: Record<string, string> = {};
    if (options.headers) {
      if (options.headers instanceof Headers) {
        options.headers.forEach((value, key) => {
          headers[key] = value;
        });
      } else if (Array.isArray(options.headers)) {
        options.headers.forEach(([key, value]) => {
          headers[key] = value;
        });
      } else {
        Object.assign(headers, options.headers);
      }
    }

    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }
    if (!headers['Content-Type'] && options.body) {
      headers['Content-Type'] = 'application/json';
    }

    let response: Response;
    try {
      response = await fetch(url, {
        ...options,
        headers,
      });
    } catch (err) {
      throw new ApiError(0, 'NETWORK_ERROR', `Failed to connect to Semagist backend: ${(err as Error).message}`);
    }

    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const errorJson = await response.json();
        if (errorJson?.detail) {
          detail = typeof errorJson.detail === 'string'
            ? errorJson.detail
            : errorJson.detail.message || JSON.stringify(errorJson.detail);
        }
      } catch {
        // Fall back to status text
        detail = response.statusText || detail;
      }

      if (response.status === 401) {
        throw new ApiError(401, 'UNAUTHORIZED', `Unauthorized: ${detail}`);
      } else if (response.status === 404) {
        throw new ApiError(404, 'NOT_FOUND', `Not found: ${detail}`);
      } else if (response.status === 429) {
        if (detail === RUN_BUSY_MESSAGE) {
          throw new ApiError(429, 'RUN_BUSY', detail, Number(response.headers?.get('Retry-After')) || 5);
        }
        throw new ApiError(429, 'QUOTA_EXCEEDED', detail);
      } else if (response.status === 413) {
        throw new ApiError(413, 'PAYLOAD_TOO_LARGE', `Payload too large: ${detail}`);
      }
      throw new ApiError(response.status, 'API_ERROR', detail);
    }

    return response.json() as Promise<T>;
  }

  async getChatState(chatId: string): Promise<import('./types').ChatBudget> {
    return this.request(`/api/v1/agent/chats/${encodeURIComponent(chatId)}`);
  }

  async getSession(): Promise<SessionResponse> {
    return this.request<SessionResponse>('/api/v1/session');
  }

  async ingestPaper(req: PaperIngestRequest): Promise<PaperIngestResponse> {
    return this.request<PaperIngestResponse>('/api/v1/papers/ingest', {
      method: 'POST',
      body: JSON.stringify(req),
    });
  }

  async getPaperStatus(paperId: string): Promise<PaperStatusResponse> {
    return this.request<PaperStatusResponse>(`/api/v1/papers/${encodeURIComponent(paperId)}/status`);
  }

  async retrieve(req: RetrieveRequest): Promise<EvidenceResult> {
    return this.request<EvidenceResult>('/api/v1/retrieve', {
      method: 'POST',
      body: JSON.stringify(req),
    });
  }

  async createAgentRun(req: AgentRunRequest, signal?: AbortSignal, onQueued?: () => void): Promise<AgentRunResponse> {
    validateImageRequest(req);
    await this.ensureSession();
    const session = this.token;
    const body = JSON.stringify(req);
    // Keep in-flight POSTs observable so the hook can cancel late admission.
    return waitForRunSlot(() => this.request<AgentRunResponse>(
      '/api/v1/agent/runs', {method: 'POST', body}, session,
    ), signal, onQueued);
  }

  async getAgentRun(runId: string): Promise<AgentRunResponse> {
    return this.request<AgentRunResponse>(`/api/v1/agent/runs/${encodeURIComponent(runId)}`);
  }

  async cancelAgentRun(runId: string): Promise<AgentRunResponse> {
    return this.request<AgentRunResponse>(
      `/api/v1/agent/runs/${encodeURIComponent(runId)}/cancel`,
      { method: 'POST' }
    );
  }

  async streamAgentRunEvents(
    runId: string,
    onEvent: (event: any) => void,
    signal?: AbortSignal
  ): Promise<void> {
    await this.ensureSession();
    const url = `${this.baseUrl}/api/v1/agent/runs/${encodeURIComponent(runId)}/events`;
    const headers: Record<string, string> = {
      Accept: 'text/event-stream',
    };
    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }

    const response = await fetch(url, { headers, signal });
    if (!response.ok) {
      throw new ApiError(response.status, 'STREAM_ERROR', `Events stream failed with status ${response.status}`);
    }
    if (!response.body) return;

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        if (buffer.length > 4 * 1024 * 1024) throw new Error('Events stream exceeded its limit');
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          const trimmed = line.trim();
          if (trimmed.startsWith('data: ')) {
            const jsonStr = trimmed.slice(6).trim();
            try {
              const parsed = JSON.parse(jsonStr);
              onEvent(parsed);
            } catch {
              // ignore malformed lines
            }
          }
        }
      }
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }
}
