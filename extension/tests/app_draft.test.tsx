/** @vitest-environment jsdom */
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { it, expect, vi } from 'vitest';
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
const state = vi.hoisted(() => ({ paperId: null as string | null, analyzing: true, analyze: vi.fn(), startRun: vi.fn(), url: 'https://arxiv.org/html/p1v1' }));
vi.mock('../src/sidepanel/usePaper', () => ({ usePaper: () => ({
  context: { pageType: 'html', arxivId: 'p1', canonicalUrl: state.url, version: 'v1' },
  paperId: state.paperId, loading: false, analyzing: state.analyzing, analyze: state.analyze, paperStatus: null,
}) }));
vi.mock('../src/sidepanel/useAgentRun', () => ({ useAgentRun: () => ({
  messages: [], evidence: [], history: [], answerBlocks: [], polling: false, startRun: state.startRun,
}) }));
import { AuthenticatedReader as App } from '../src/sidepanel/App';
import { ApiClient } from '../src/api/client';
vi.spyOn(ApiClient.prototype,'getAccount').mockResolvedValue({owner_id:'owner',name:'Researcher',research_area:'AI',nationality:'Vietnamese',memory_enabled:true,onboarded:true,identities:[],auth_providers:{google:false,github:false}});

it('preserves the question typed while the same paper finishes indexing', async () => {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<App />));
  const textarea = container.querySelector('textarea')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(textarea, 'Từ paper trên, tôi có thể tìm hướng mới');
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
  });
  state.paperId = 'indexed-p1';
  await act(async () => root.render(<App />));
  expect(container.querySelector('textarea')!.value).toBe('Từ paper trên, tôi có thể tìm hướng mới');
  state.url = 'https://arxiv.org/html/p2v1';
  await act(async () => root.render(<App />));
  expect(container.querySelector('textarea')!.value).toBe('');
  await act(async () => root.unmount());
  container.remove();
});


it('shows the first turn during indexing and retries it without losing the next draft', async () => {
  state.paperId = null;
  state.analyzing = false;
  let finish!: (id: string | null) => void;
  state.analyze.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
    .mockResolvedValueOnce('indexed');
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => root.render(<App />));
  const input = container.querySelector('textarea')!;
  const type = async (text: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, text);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await type('Read my chart');
  await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="Send question"]')!.click());
  expect(container.querySelector('.message-user-bubble')?.textContent).toContain('Read my chart');
  expect(container.textContent).toContain('Indexing the paper');
  expect(input.disabled).toBe(false);
  await type('Next draft');
  await act(async () => finish(null));
  const retry = Array.from(container.querySelectorAll('button')).find(b => b.textContent === 'Retry question');
  await act(async () => retry!.click());
  expect(state.startRun).toHaveBeenCalledWith('Read my chart', undefined, 'indexed', expect.anything());
  expect(input.value).toBe('Next draft');
  await act(async () => root.unmount());
  container.remove();
});
