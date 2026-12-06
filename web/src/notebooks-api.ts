import { getAccountToken } from './account-api.ts';
import { apiUrl } from './environment.ts';
import type {
  NotebookBlock,
  NotebookDocument,
  NotebookSummary,
} from '../../extension/src/sidepanel/notebook/notebook-model';

export type { NotebookBlock, NotebookDocument, NotebookSummary };

async function notebookHeaders(): Promise<Record<string, string>> {
  const token = await getAccountToken();
  const headers: Record<string, string> = {
    Accept: 'application/json',
    'Content-Type': 'application/json',
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

async function readApiError(res: Response, fallback: string): Promise<string> {
  try {
    const data = (await res.json()) as { detail?: string | { message?: unknown } };
    if (typeof data?.detail === 'string' && data.detail.trim()) return data.detail;
    if (data.detail && typeof data.detail === 'object' && typeof data.detail.message === 'string') return data.detail.message;
  } catch {
    // Ignore parse errors
  }
  return fallback;
}

export async function listNotebooks(signal?: AbortSignal): Promise<NotebookSummary[]> {
  const res = await fetch(apiUrl('/api/v1/notebooks'), {
    headers: await notebookHeaders(),
    signal,
  });
  if (!res.ok) throw new Error(await readApiError(res, 'Could not load notebooks.'));
  return (await res.json()) as NotebookSummary[];
}

export async function getNotebook(
  paperKey: string,
  signal?: AbortSignal
): Promise<NotebookDocument> {
  const res = await fetch(apiUrl(`/api/v1/notebooks/${encodeURIComponent(paperKey)}`), {
    headers: await notebookHeaders(),
    signal,
  });
  if (!res.ok) throw new Error(await readApiError(res, 'Could not load paper notebook.'));
  return (await res.json()) as NotebookDocument;
}

export async function saveNotebook(
  paperKey: string,
  payload: { paper_title?: string; canonical_url?: string; blocks: NotebookBlock[] }
): Promise<NotebookDocument> {
  const res = await fetch(apiUrl(`/api/v1/notebooks/${encodeURIComponent(paperKey)}`), {
    method: 'PUT',
    headers: await notebookHeaders(),
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(await readApiError(res, 'Could not save paper notebook.'));
  return (await res.json()) as NotebookDocument;
}

export async function deleteNotebook(paperKey: string): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/notebooks/${encodeURIComponent(paperKey)}`), {
    method: 'DELETE',
    headers: await notebookHeaders(),
  });
  if (!res.ok) throw new Error(await readApiError(res, 'Could not delete paper notebook.'));
}
