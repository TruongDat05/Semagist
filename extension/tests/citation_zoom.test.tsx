/** @vitest-environment jsdom */
import {act} from 'react';
import {createRoot, type Root} from 'react-dom/client';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {ConversationView} from '../src/sidepanel/ConversationView';
import {Citation} from '../src/sidepanel/Citation';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
let host: HTMLDivElement, root: Root;
beforeEach(() => {
  localStorage.clear();
  host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const conversation = () => <ConversationView messages={[
  {id: 'u', role: 'user', content: 'Explain', timestamp: 1},
  {id: 'a', role: 'assistant', content: 'Answer', timestamp: 2, status: 'completed'},
]} onJump={() => {}} onRetry={() => {}} isBusy={false} />;
const button = (label: string) => host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!;
const scale = () => (host.querySelector('.conversation-container') as HTMLElement).style.getPropertyValue('--agent-text-scale');

it('bounds and persists agent text size, restores it on remount, and resets it', async () => {
  await act(async () => root.render(conversation()));
  expect(scale()).toBe('1');
  for (let i = 0; i < 7; i++) await act(async () => button('Larger agent text').click());
  expect(scale()).toBe('1.5');
  expect(button('Larger agent text').disabled).toBe(true);
  expect(localStorage.getItem('semagist_agent_text_zoom')).toBe('150');
  expect(host.querySelector('.message-user-bubble')?.getAttribute('style')).toBeNull();
  await act(async () => root.unmount());
  root = createRoot(host);
  await act(async () => root.render(conversation()));
  expect(scale()).toBe('1.5');
  for (let i = 0; i < 9; i++) await act(async () => button('Smaller agent text').click());
  expect(scale()).toBe('0.8');
  expect(button('Smaller agent text').disabled).toBe(true);
  await act(async () => button('Reset agent text size').click());
  expect(scale()).toBe('1');
  expect(localStorage.getItem('semagist_agent_text_zoom')).toBe('100');
});

it('falls back for malformed preferences and stays usable when persistence fails', async () => {
  localStorage.setItem('semagist_agent_text_zoom', 'broken');
  await act(async () => root.render(conversation()));
  expect(scale()).toBe('1');
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Blocked'); });
  await act(async () => button('Larger agent text').click());
  expect(scale()).toBe('1.1');
});

it('does not overwrite a user change with a delayed Chrome preference read', async () => {
  let resolveRead!: (value: object) => void;
  const saved = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('chrome', {storage: {local: {get: () => new Promise(resolve => { resolveRead = resolve; }), set: saved}}});
  await act(async () => root.render(conversation()));
  await act(async () => button('Larger agent text').click());
  await act(async () => resolveRead({semagist_agent_text_zoom: 80}));
  expect(scale()).toBe('1.1');
  expect(saved).toHaveBeenCalledWith({semagist_agent_text_zoom: 110});
});

it('expands exact supporting text, copies the complete passage and preserves source navigation', async () => {
  const text = 'Verbatim evidence with $x^2$ and a long paragraph. '.repeat(30);
  const onSelect = vi.fn();
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', {value: {writeText}, configurable: true});
  await act(async () => root.render(<Citation id="p1" label={1} source={{passage_id: 'p1', text, section_heading: 'Results'}} onSelect={onSelect} />));
  const trigger = host.querySelector<HTMLButtonElement>('.citation-link')!;
  await act(async () => trigger.focus());
  const popup = document.querySelector('.citation-popover')!;
  const expand = popup.querySelector<HTMLButtonElement>('button[aria-controls]')!;
  expect(expand.getAttribute('aria-expanded')).toBe('false');
  await act(async () => expand.click());
  expect(popup.classList.contains('is-expanded')).toBe(true);
  expect(expand.getAttribute('aria-expanded')).toBe('true');
  await act(async () => popup.querySelector<HTMLButtonElement>('[aria-label="Copy source passage"]')!.click());
  expect(writeText).toHaveBeenCalledWith(text);
  expect(popup.querySelector('[role="status"]')?.textContent).toBe('Copied');
  await act(async () => popup.querySelector<HTMLButtonElement>('[aria-label="Jump to passage in paper"]')!.click());
  expect(onSelect).toHaveBeenCalledWith('p1');
  expect(document.querySelector('.citation-popover')).toBeNull();
});
