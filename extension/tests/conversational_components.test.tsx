/**
 * @vitest-environment jsdom
 */

// @ts-ignore
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

import { act } from 'react';
import { createRoot, Root } from 'react-dom/client';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { Composer } from '../src/sidepanel/Composer';
import { ActivityProgress } from '../src/sidepanel/ActivityProgress';
import { Answer } from '../src/sidepanel/Answer';
import { Header } from '../src/sidepanel/Header';
import { ConversationView } from '../src/sidepanel/ConversationView';
import { ComparePapersBar } from '../src/sidepanel/ComparePapersBar';
import { ChatMessage } from '../src/sidepanel/useAgentRun';
import { ApiClient } from '../src/api/client';
import { useAgentRun } from '../src/sidepanel/useAgentRun';
import { EvidenceItem } from '../src/api/types';
import { PageType } from '../src/messages';

function setInputValue(el: HTMLTextAreaElement, val: string) {
  const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set;
  if (nativeSetter) {
    nativeSetter.call(el, val);
  } else {
    el.value = val;
  }
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

describe('Conversational UI Components and State Machine', () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    if (container.parentNode) {
      container.parentNode.removeChild(container);
    }
  });

  it('offers a retry after cancellation using the current composer selection', async () => {
    const onRetry = vi.fn();
    const messages: ChatMessage[] = [{id:'u',role:'user',content:'Explain the method',timestamp:1},
      {id:'a',role:'assistant',content:'',timestamp:2,status:'cancelled',isStreaming:false}];
    await act(async () => root.render(<ConversationView messages={messages} onFollowUp={vi.fn()}
      onJump={vi.fn()} onSaveAnswer={vi.fn()} onRetry={onRetry} isBusy={false} exhausted={false} />));
    const retry = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('Retry question'));
    expect(retry).toBeTruthy();
    await act(async () => retry!.click());
    expect(onRetry).toHaveBeenCalledOnce();
  });

  describe('Composer Component', () => {
    it('keeps drafts editable and ignores Enter without cancelling a pending response', async () => {
      const onSend = vi.fn(), onStop = vi.fn();
      const render = (busy: boolean) => act(async () => root.render(
        <Composer onSend={onSend} onStop={onStop} isBusy={busy} />));
      await render(true);
      const area = container.querySelector('textarea')!;
      const enter = (keyCode = 13) => area.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', keyCode, bubbles: true}));
      expect(area.disabled).toBe(false);
      await act(async () => { setInputValue(area, 'Giải thích đơn giản hơn'); enter(); });
      expect(onStop).not.toHaveBeenCalled();
      expect(onSend).not.toHaveBeenCalled();
      await render(false);
      await act(async () => { enter(229); });
      expect(onSend).not.toHaveBeenCalled();
      await act(async () => { enter(); enter(); });
      expect(onSend).toHaveBeenCalledTimes(1);
      expect(onSend).toHaveBeenCalledWith('Giải thích đơn giản hơn');
    });

    it('uses one profile for technical questions', async () => {
      const onSend = vi.fn();
      await act(async () => root.render(<Composer onSend={onSend} onStop={vi.fn()} isBusy={false} />));
      expect(container.querySelector('[aria-label="Reasoning level"]')).toBeNull();
      await act(async () => setInputValue(container.querySelector('textarea')!, 'Explain the loss equation.'));
      await act(async () => (container.querySelector('.composer-btn-send') as HTMLButtonElement).click());
      expect(onSend).toHaveBeenCalledWith('Explain the loss equation.');
    });

    it('renders textarea with placeholder and handles Enter to send', async () => {
      const onSend = vi.fn();
      const onStop = vi.fn();

      await act(async () => {
        root.render(
          <Composer
            onSend={onSend}
            onStop={onStop}
            isBusy={false}
            disabled={false}
            placeholder="Ask a question..."
          />
        );
      });

      const textarea = container.querySelector('textarea') as HTMLTextAreaElement;
      expect(textarea).not.toBeNull();
      expect(textarea.placeholder).toBe('Ask a question...');

      // Type text using setter helper
      await act(async () => {
        setInputValue(textarea, 'What is the main contribution?');
      });

      // Press Enter without shift
      await act(async () => {
        const enterEvent = new KeyboardEvent('keydown', {
          key: 'Enter',
          code: 'Enter',
          bubbles: true,
          cancelable: true,
        });
        textarea.dispatchEvent(enterEvent);
      });

      expect(onSend).toHaveBeenCalledWith('What is the main contribution?');
    });

    it('adds newline on Shift+Enter without sending', async () => {
      const onSend = vi.fn();
      const onStop = vi.fn();

      await act(async () => {
        root.render(
          <Composer
            onSend={onSend}
            onStop={onStop}
            isBusy={false}
            disabled={false}
          />
        );
      });

      const textarea = container.querySelector('textarea') as HTMLTextAreaElement;

      await act(async () => {
        setInputValue(textarea, 'Line 1');
      });

      // Press Shift+Enter
      await act(async () => {
        const shiftEnterEvent = new KeyboardEvent('keydown', {
          key: 'Enter',
          code: 'Enter',
          shiftKey: true,
          bubbles: true,
          cancelable: true,
        });
        textarea.dispatchEvent(shiftEnterEvent);
      });

      expect(onSend).not.toHaveBeenCalled();
    });

    it('respects IME composition and does NOT send when composing (Vietnamese Telex/VNI)', async () => {
      const onSend = vi.fn();
      const onStop = vi.fn();

      await act(async () => {
        root.render(
          <Composer
            onSend={onSend}
            onStop={onStop}
            isBusy={false}
            disabled={false}
          />
        );
      });

      const textarea = container.querySelector('textarea') as HTMLTextAreaElement;

      // Start IME composition
      await act(async () => {
        textarea.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }));
      });

      // Enter during IME composition
      await act(async () => {
        const enterDuringIme = new KeyboardEvent('keydown', {
          key: 'Enter',
          code: 'Enter',
          bubbles: true,
          cancelable: true,
        });
        Object.defineProperty(enterDuringIme, 'isComposing', { value: true });
        textarea.dispatchEvent(enterDuringIme);
      });

      expect(onSend).not.toHaveBeenCalled();

      // End IME composition
      await act(async () => {
        setInputValue(textarea, 'Mô hình hoạt động như thế nào?');
        textarea.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true }));
      });

      // Normal Enter after composition ended
      await act(async () => {
        const enterAfterIme = new KeyboardEvent('keydown', {
          key: 'Enter',
          code: 'Enter',
          bubbles: true,
          cancelable: true,
        });
        textarea.dispatchEvent(enterAfterIme);
      });

      expect(onSend).toHaveBeenCalledWith('Mô hình hoạt động như thế nào?');
    });

    it('shows Stop button while running and triggers onStop', async () => {
      const onSend = vi.fn();
      const onStop = vi.fn();

      await act(async () => {
        root.render(
          <Composer
            onSend={onSend}
            onStop={onStop}
            isBusy={true}
            disabled={false}
          />
        );
      });

      const stopBtn = container.querySelector('.composer-btn-stop') as HTMLButtonElement;
      expect(stopBtn).not.toBeNull();
      expect(stopBtn.getAttribute('aria-label')).toBe('Stop generating response');

      await act(async () => {
        stopBtn.click();
      });

      expect(onStop).toHaveBeenCalled();
    });

    it('preserves draft and handles draft updates', async () => {
      const onSend = vi.fn();
      const onDraftChange = vi.fn();

      await act(async () => {
        root.render(
          <Composer
            draftText="Draft question saved"
            onDraftChange={onDraftChange}
            onSend={onSend}
            onStop={vi.fn()}
            isBusy={false}
            disabled={false}
          />
        );
      });

      const textarea = container.querySelector('textarea') as HTMLTextAreaElement;
      expect(textarea.value).toBe('Draft question saved');

      await act(async () => {
        setInputValue(textarea, 'Updated draft');
      });

      expect(onDraftChange).toHaveBeenCalledWith('Updated draft');
    });

    it('sends a text question without a mode selector', async () => {
      const onSend = vi.fn();

      await act(async () => {
        root.render(
          <Composer
            onSend={onSend}
            onStop={vi.fn()}
            isBusy={false}
            disabled={false}
          />
        );
      });

      expect(container.querySelectorAll('.mode-chip')).toHaveLength(0);

      const textarea = container.querySelector('textarea') as HTMLTextAreaElement;
      await act(async () => {
        setInputValue(textarea, 'Quick summary?');
      });

      const sendBtn = container.querySelector('.composer-btn-send') as HTMLButtonElement;
      await act(async () => {
        sendBtn.click();
      });

      expect(onSend).toHaveBeenCalledWith('Quick summary?');
    });

    it('renders file and image upload action buttons and drop zone', async () => {
      await act(async () => {
        root.render(
          <Composer
            onSend={vi.fn()}
            onStop={vi.fn()}
            isBusy={false}
            disabled={false}
          />
        );
      });

      const actionBtns = container.querySelectorAll('.composer-icon-action-btn');
      expect(actionBtns.length).toBe(1); // Images only

      // Check hidden file inputs exist
      const fileInputs = container.querySelectorAll('input[type="file"]');
      expect(fileInputs.length).toBe(1);
      expect((actionBtns[0] as HTMLButtonElement).disabled).toBe(false);
    });
  });

  it('hides suggestions returned by older runs', async () => {
    const follow = vi.fn();
    await act(async () => root.render(<ConversationView messages={[{id:'a',role:'assistant',timestamp:0,status:'completed',content:'A supported explanation.',answerBlocks:[{text:'A supported explanation.',evidence_ids:['p1']}],followUps:['How would we isolate the retriever in an ablation?']}]} onFollowUp={follow} onSelectEvidence={vi.fn()} onJump={vi.fn()} onSaveAnswer={vi.fn()} onRetry={vi.fn()} isBusy={false} />));
    expect(container.querySelector('.follow-up-question')).toBeNull();
    expect(container.textContent).not.toContain('isolate the retriever');
    expect(container.querySelector('.starter-chip')).toBeNull();
  });

  it('announces a full context and disables sending until a new session', async () => {
    await act(async () => root.render(<Composer onSend={vi.fn()} onStop={vi.fn()} isBusy={false} tokensUsed={500000} exhausted draftText="Another question" />));
    expect(container.querySelector('[role=meter]')?.getAttribute('aria-valuenow')).toBe('500000');
    expect((container.querySelector('.composer-btn-send') as HTMLButtonElement).disabled).toBe(true);
    expect(container.textContent).toContain('Vui lòng tạo session mới');
  });

  it('shows percentage of remaining 2M window inside tooltip on the circular meter', async () => {
    await act(async () => root.render(<Composer onSend={vi.fn()} onStop={vi.fn()} isBusy={false} tokensUsed={200000} tokenLimit={2000000} />));
    const meter = container.querySelector('[role=meter]') as HTMLElement;
    expect(meter.getAttribute('aria-valuemax')).toBe('2000000');
    expect(meter.getAttribute('aria-valuetext')).toBe('90% window left');
    expect(container.querySelector('.token-meter-tooltip')?.textContent).toBe('90% window left');
  });

  describe('ActivityProgress Component', () => {
    it('shows the active operation and preserves the outcome in an expandable activity log', async () => {
      const started = {action_name: 'searching_literature', operation_id: 'search-1',
        phase: 'started' as const, message: 'Searching external literature…'};
      await act(async () => root.render(<ActivityProgress running steps={[started]} />));
      expect(container.querySelector('[role=status]')?.textContent).toContain(started.message);

      const failed = {...started, phase: 'failed' as const, message: 'External search timed out.'};
      await act(async () => root.render(<ActivityProgress running={false} steps={[failed]} />));
      expect(container.querySelector('[role=status]')).toBeNull();
      const details = container.querySelector('details')!;
      expect(details.open).toBe(false);
      expect(details.querySelector('summary')?.textContent).toContain('Research stopped');
      expect(details.querySelector('li')?.textContent).toContain(failed.message);
      expect(details.querySelector('li .is-failed')?.textContent).toBe('Interrupted');
    });
  });

  describe('Answer Component', () => {
    it('renders answer text, citation badges, and handles citation preview & jump to source', async () => {
      const onJump = vi.fn();
      const onSelectEvidence = vi.fn();
      const onSaveAnswer = vi.fn();

      const answerBlocks = [
        {
          text: 'The Transformer model relies entirely on self-attention [p1]. Multi-head attention allows joint attending [p2].',
          evidence_ids: ['p1', 'p2'],
        },
      ];

      const evidence: EvidenceItem[] = [
        {
          passage_id: 'p1',
          parent_passage_id: 'p1',
          rank: 1,
          score: 3.5,
          section_heading: '1 Introduction',
          section_path: '1 Introduction',
          text: 'The Transformer is the first transduction model relying entirely on self-attention.',
          locator: { element_id: 'p1' },
        },
        {
          passage_id: 'p2',
          parent_passage_id: 'p2',
          rank: 2,
          score: 2.8,
          section_heading: '3.2 Multi-Head Attention',
          section_path: '3 Model Architecture > 3.2 Multi-Head Attention',
          text: 'Multi-head attention allows the model to jointly attend to information from different representation subspaces.',
          locator: { element_id: 'p2' },
        },
      ];

      await act(async () => {
        root.render(
          <Answer
            answerBlocks={answerBlocks}
            evidence={evidence}
            onSelectEvidence={onSelectEvidence}
            onJump={onJump}
            onSaveAnswer={onSaveAnswer}
          />
        );
      });

      // Verify citation badges
      const badges = container.querySelectorAll('.citation-link');
      expect(badges.length).toBe(2);
      expect(badges[0].textContent).toBe('[1]');

      // Hover/focus exposes the exact source without changing the answer layout.
      await act(async () => (badges[0] as HTMLButtonElement).focus());
      const preview = document.querySelector('.citation-popover');
      expect(preview?.textContent).toContain('1 Introduction');
      expect(preview?.textContent).toContain('The Transformer is the first transduction model');
      await act(async () => (preview?.querySelector('button') as HTMLButtonElement).click());
      expect(onJump).toHaveBeenCalledWith(expect.objectContaining({passage_id: 'p1'}));
      expect(container.querySelector('.citation-preview-card')).toBeNull();
      expect(container.querySelector<HTMLDetailsElement>('.answer-references')?.open).toBe(false);
    });

    it('copies answer text to clipboard and shows feedback', async () => {
      const writeTextMock = vi.fn().mockResolvedValue(undefined);
      Object.assign(navigator, {
        clipboard: { writeText: writeTextMock },
      });

      const answerBlocks = [{ text: 'Answer for clipboard test.', evidence_ids: [] }];

      await act(async () => {
        root.render(
          <Answer
            answerBlocks={answerBlocks}
            evidence={[{passage_id: 'C1', parent_passage_id: 'C1', text: 'Source fixture', section_heading: 'Method', section_path: 'Method', rank: 1, score: 1, locator: {element_id: 'C1'}, contributing_chunks: []}]}
            onSelectEvidence={vi.fn()}
          />
        );
      });

      const copyBtn = container.querySelector('.action-btn[title="Copy answer"]') as HTMLButtonElement;
      expect(copyBtn).not.toBeNull();

      await act(async () => {
        copyBtn.click();
      });

      expect(writeTextMock).toHaveBeenCalledWith('Answer for clipboard test.');
      expect(copyBtn.getAttribute('title')).toBe('Copied to clipboard');
    });

    it('triggers save note and shows saved confirmation', async () => {
      const onSaveAnswer = vi.fn();
      const answerBlocks = [{ text: 'Groundbreaking finding.', evidence_ids: ['p1'] }];

      await act(async () => {
        root.render(
          <Answer
            answerBlocks={answerBlocks}
            evidence={[{passage_id: 'C1', parent_passage_id: 'C1', text: 'Source fixture', section_heading: 'Method', section_path: 'Method', rank: 1, score: 1, locator: {element_id: 'C1'}, contributing_chunks: []}]}
            onSelectEvidence={vi.fn()}
            onSaveAnswer={onSaveAnswer}
          />
        );
      });

      const saveBtn = container.querySelector('.action-btn[title="Save to notes"]') as HTMLButtonElement;
      expect(saveBtn).not.toBeNull();

      await act(async () => {
        saveBtn.click();
      });

      expect(onSaveAnswer).toHaveBeenCalledWith('Groundbreaking finding.');
      expect(saveBtn.getAttribute('title')).toBe('Saved to notes');
    });
  });

  describe('Header Component', () => {
    it('displays paper metadata, indexing status, theme toggle, and new chat', async () => {
      const onNewConversation = vi.fn();
      const onToggleTheme = vi.fn();

      await act(async () => {
        root.render(
          <Header
            context={{
              isSupported: true,
              arxivId: '2504.01346',
              version: 'v4',
              pageType: PageType.HTML,
              canonicalUrl: 'https://arxiv.org/html/2504.01346v4',
              htmlUrl: 'https://arxiv.org/html/2504.01346v4',
            }}
            paperStatus={{
              paper_id: 'paper_survey_1',
              title: 'Reasoning in Large Language Models: A Comprehensive Survey',
              arxiv_id: '2504.01346',
              version: 'v4',
              lexical_ready: true,
              semantic_ready: true,
            }}
            theme="dark"
            onToggleTheme={onToggleTheme}
            onNewConversation={onNewConversation}
            isBusy={false}
          />
        );
      });

      expect(container.textContent).toContain('Semagist');
      expect(container.textContent).toContain('2504.01346');
      expect(container.textContent).toContain('(v4)');
      expect(container.textContent).toContain('Dense Ready');
      expect(container.querySelector('[aria-label="Answering Mode"]')).toBeNull();
      expect(container.textContent).toContain('Reasoning in Large Language Models');

      // Theme toggle
      const themeBtn = container.querySelector('.icon-control-btn[title*="theme"]') as HTMLButtonElement;
      expect(themeBtn).not.toBeNull();
      await act(async () => {
        themeBtn.click();
      });
      expect(onToggleTheme).toHaveBeenCalled();

      // New chat
      const newChatBtn = container.querySelector('.icon-control-btn[title="Start a new conversation"]') as HTMLButtonElement;
      expect(newChatBtn).not.toBeNull();
      await act(async () => {
        newChatBtn.click();
      });
      expect(onNewConversation).toHaveBeenCalled();
    });
  });

  describe('ConversationView & Starter Prompts', () => {
    it('has no generic starter questions in an empty conversation', async () => {
      await act(async () => root.render(<ConversationView messages={[]} onFollowUp={vi.fn()}
        onSelectEvidence={vi.fn()} onJump={vi.fn()} onSaveAnswer={vi.fn()} onRetry={vi.fn()} isBusy={false} />));
      expect(container.textContent).toContain('Explore this paper');
      expect(container.querySelector('.starter-chip')).toBeNull();
    });

    it('renders conversational messages and retry action for error messages', async () => {
      const onRetry = vi.fn();
      const messages: ChatMessage[] = [
        {
          id: 'm1',
          role: 'user',
          content: 'Explain self-attention simply.',
          timestamp: Date.now(),
        },
        {
          id: 'm2',
          role: 'assistant',
          content: '',
          status: 'failed',
          error: 'Connection interrupted',
          timestamp: Date.now(),
        },
      ];

      await act(async () => {
        root.render(
          <ConversationView
            messages={messages}
            onFollowUp={vi.fn()}
            onSelectEvidence={vi.fn()}
            onJump={vi.fn()}
            onSaveAnswer={vi.fn()}
            onRetry={onRetry}
            isBusy={false}
          />
        );
      });

      expect(container.textContent).toContain('Explain self-attention simply.');
      expect(container.textContent).toContain('Connection interrupted');

      const retryBtn = container.querySelector('.retry-btn') as HTMLButtonElement;
      expect(retryBtn).not.toBeNull();
      await act(async () => {
        retryBtn.click();
      });

      expect(onRetry).toHaveBeenCalled();
    });
  });

  describe('useAgentRun Streaming and Cancellation', () => {
    it('shows approved blocks before completion and retains evidence from each block', async () => {
      const client = new ApiClient({token: 'test-token'});
      const run = {run_id: 'live-blocks', paper_id: 'paper_1', status: 'queued' as const};
      vi.spyOn(client, 'createAgentRun').mockResolvedValue(run);
      let send!: Parameters<ApiClient['streamAgentRunEvents']>[1];
      let close!: () => void;
      vi.spyOn(client, 'streamAgentRunEvents').mockImplementation((_runId, onEvent) => {
        send = onEvent;
        return new Promise(resolve => { close = resolve; });
      });

      let hook!: ReturnType<typeof useAgentRun>;
      function Harness() {
        hook = useAgentRun({client, paperId: 'paper_1'});
        return null;
      }
      await act(async () => root.render(<Harness />));
      let pending!: Promise<void>;
      await act(async () => { pending = hook.startRun('Derive the gradient'); });

      const block = {text: 'First checked statement.', evidence_ids: ['source-1']};
      const derivation = {text: 'Derivation using the formula.', evidence_ids: ['source-2']};
      await act(async () => {
        send({type: 'answer_block', index: 0, verified: false, block: {text: 'Unverified draft.', evidence_ids: []}});
        send({type: 'answer_block', index: 0, verified: true, block, evidence: [{passage_id: 'source-1'}]});
        send({type: 'answer_block', index: 1, verified: true, block: derivation, evidence: [{passage_id: 'source-2'}]});
      });
      expect(hook.polling).toBe(true);
      expect(hook.messages.at(-1)?.answerBlocks).toEqual([block, derivation]);
      expect(hook.messages.at(-1)?.evidence?.map(item => item.passage_id)).toEqual(['source-1', 'source-2']);

      await act(async () => {
        send({type: 'done', ...run, status: 'completed', answer_blocks: [block, derivation], evidence: []});
        close();
        await pending;
      });
      expect(hook.polling).toBe(false);
      expect(hook.history.at(-1)?.content).not.toContain('Unverified draft.');
    });

    it('receives streaming events and populates conversational assistant message', async () => {
      const client = new ApiClient({ token: 'test-token' });

      vi.spyOn(client, 'createAgentRun').mockResolvedValue({
        run_id: 'run_stream_test',
        paper_id: 'paper_1',
        status: 'queued',
      });

      vi.spyOn(client, 'streamAgentRunEvents').mockImplementation(async (runId, onEvent) => {
        onEvent({
          type: 'activity', state: 'searching_paper', operation_id: 'search', phase: 'started',
          message: 'Searching the paper…',
        });
        onEvent({
          type: 'activity', state: 'searching_paper', operation_id: 'search', phase: 'completed',
          message: 'Found 3 passages',
        });
        onEvent({ type: 'delta', delta: 'PRIVATE DRAFT' });
        onEvent({
          type: 'done',
          status: 'completed',
          serving_model: 'configured-chat-model',
          answer_blocks: [{ text: 'Attention is all you need.', evidence_ids: ['p1'] }],
          evidence: [
            {
              passage_id: 'p1',
              parent_passage_id: 'p1',
              rank: 1,
              score: 3.0,
              section_heading: 'Intro',
              section_path: 'Intro',
              text: 'Attention is all you need.',
              locator: { element_id: 'p1' },
            },
          ],
        });
      });

      let hook: any = null;
      function Harness() {
        hook = useAgentRun({ client, paperId: 'paper_1' });
        return null;
      }

      await act(async () => {
        root.render(<Harness />);
      });

      await act(async () => {
        await hook.startRun('What is attention?');
      });

      expect(hook.status).toBe('completed');
      expect(hook.servingModel).toBe('configured-chat-model');
      expect(hook.messages).toHaveLength(2);
      expect(hook.messages[0].role).toBe('user');
      expect(hook.messages[0].content).toBe('What is attention?');
      expect(hook.messages[1].role).toBe('assistant');
      expect(hook.messages[1].content).toBe('Attention is all you need.');
      expect(hook.messages[1].stepProgress).toEqual([
        {action_name: 'searching_paper', operation_id: 'search', phase: 'completed', message: 'Found 3 passages'},
      ]);
      expect(JSON.stringify(hook.messages)).not.toContain('PRIVATE DRAFT');
      expect(hook.evidence).toHaveLength(1);
    });

    it('cancels running agent and prevents late events from overwriting state', async () => {
      const client = new ApiClient({ token: 'test-token' });

      vi.spyOn(client, 'createAgentRun').mockResolvedValue({
        run_id: 'run_cancel_test',
        paper_id: 'paper_1',
        status: 'queued',
      });

      vi.spyOn(client, 'cancelAgentRun').mockResolvedValue({
        run_id: 'run_cancel_test',
        paper_id: 'paper_1',
        status: 'cancelled',
      });

      let emitLateEvent: ((event: any) => void) | null = null;
      vi.spyOn(client, 'streamAgentRunEvents').mockImplementation(async (runId, onEvent, signal) => {
        emitLateEvent = onEvent;
        return new Promise((resolve) => {
          signal?.addEventListener('abort', () => resolve());
        });
      });

      let hook: any = null;
      function Harness() {
        hook = useAgentRun({ client, paperId: 'paper_1' });
        return null;
      }

      await act(async () => {
        root.render(<Harness />);
      });

      await act(async () => {
        // Start run without awaiting the entire long-lived stream
        hook.startRun('Long question to cancel');
      });

      // Polling is active or status is queued
      expect(hook.polling || hook.status === 'queued').toBe(true);

      // Cancel run
      await act(async () => {
        await hook.cancelRun();
      });

      expect(hook.status).toBe('cancelled');

      // Attempt to emit late event after cancellation
      if (emitLateEvent) {
        await act(async () => {
          emitLateEvent!({
            type: 'done',
            status: 'completed',
            answer_blocks: [{ text: 'LATE STALE ANSWER', evidence_ids: [] }],
          });
        });
      }

      // Late event must be discarded
      expect(hook.status).toBe('cancelled');
      expect(hook.answerBlocks.some((b: any) => b.text === 'LATE STALE ANSWER')).toBe(false);
    });

    it('submits feedback using the real server run_id for newly generated messages', async () => {
      const client = new ApiClient({ token: 'test-token' });
      vi.spyOn(client, 'createAgentRun').mockResolvedValue({
        run_id: 'run_fresh_42',
        paper_id: 'paper_1',
        status: 'completed',
        answer_blocks: [{ text: 'Fresh grounded answer.', evidence_ids: [] }],
        evidence: [],
      });
      const fbSpy = vi.spyOn(client, 'submitRunFeedback').mockResolvedValue({
        run_id: 'run_fresh_42',
        vote: 'like',
      });

      let hook: any = null;
      function Harness() {
        hook = useAgentRun({ client, paperId: 'paper_1' });
        return null;
      }

      await act(async () => {
        root.render(<Harness />);
      });
      await act(async () => {
        await hook.startRun('Explain main result');
      });

      const assistantMsg = hook.messages.find((m: any) => m.role === 'assistant');
      expect(assistantMsg?.runId).toBe('run_fresh_42');
      await act(async () => {
        await hook.submitMessageFeedback(assistantMsg.id, 'like');
      });

      expect(fbSpy).toHaveBeenCalledWith('run_fresh_42', 'like');
      expect(hook.messages.find((m: any) => m.id === assistantMsg.id)?.userFeedback).toBe('like');
    });
  });

  describe('MarkdownRenderer Component', () => {
    it('renders headings, bold, italic, lists, and code blocks without exposing raw markdown', async () => {
      const mdSample = `### Phương pháp chính
Bài báo đề xuất **T-RAG** [C1] với cấu trúc:
- **Hierarchical Index**: phân cấp bảng
- **Multi-stage Retrieval**: truy xuất đa tầng
1. Bước 1: Khởi tạo \`index\`
2. Bước 2: Truy xuất
> Trích dẫn kết quả thực nghiệm.`;

      await act(async () => {
        root.render(
          <Answer
            answerBlocks={[{ text: mdSample, evidence_ids: ['C1'] }]}
            evidence={[{passage_id: 'C1', parent_passage_id: 'C1', text: 'Source fixture', section_heading: 'Method', section_path: 'Method', rank: 1, score: 1, locator: {element_id: 'C1'}, contributing_chunks: []}]}
            onSelectEvidence={vi.fn()}
          />
        );
      });

      // Verify headings rendered as HTML elements, not raw "###"
      const h5 = container.querySelector('h5');
      expect(h5).not.toBeNull();
      expect(h5?.textContent).toContain('Phương pháp chính');
      expect(container.textContent).not.toContain('###');

      // Verify bold rendered as <strong>, not raw "**"
      const strongs = container.querySelectorAll('strong');
      expect(strongs.length).toBeGreaterThanOrEqual(3);
      expect(strongs[0].textContent).toBe('T-RAG');
      expect(container.textContent).not.toContain('**T-RAG**');

      // Verify lists rendered as <ul> and <ol>, not raw "- " or "1. "
      const ul = container.querySelector('ul.md-ul');
      expect(ul).not.toBeNull();
      const ol = container.querySelector('ol.md-ol');
      expect(ol).not.toBeNull();

      // Verify inline code rendered as <code>, not raw backticks
      const code = container.querySelector('code.md-inline-code');
      expect(code).not.toBeNull();
      expect(code?.textContent).toBe('index');
      expect(container.textContent).not.toContain('`index`');

      // Verify blockquote rendered
      const bq = container.querySelector('blockquote.md-blockquote');
      expect(bq).not.toBeNull();

      // Verify citation link rendered as interactive button
      const citationBtn = container.querySelector('.citation-link');
      expect(citationBtn).not.toBeNull();
      expect(citationBtn?.textContent).toBe('[1]');
    });

    it('sanitizes and strips any accidental JSON, tool calls, or reasoning tags', async () => {
      const rawWithLeak = `<reasoning>Internal thinking step 1</reasoning>
<tool_call>search_evidence({"query": "leak"})</tool_call>
\`\`\`json
{"answer_blocks": [{"text": "Actual human response without leaks **highlight** [p1]."}]}
\`\`\``;

      await act(async () => {
        root.render(
          <Answer
            answerBlocks={[{ text: rawWithLeak, evidence_ids: ['p1'] }]}
            evidence={[{passage_id: 'C1', parent_passage_id: 'C1', text: 'Source fixture', section_heading: 'Method', section_path: 'Method', rank: 1, score: 1, locator: {element_id: 'C1'}, contributing_chunks: []}]}
            onSelectEvidence={vi.fn()}
          />
        );
      });

      expect(container.textContent).not.toContain('<reasoning>');
      expect(container.textContent).not.toContain('Internal thinking');
      expect(container.textContent).not.toContain('<tool_call>');
      expect(container.textContent).not.toContain('search_evidence');
      expect(container.textContent).not.toContain('{"answer_blocks"');
      expect(container.textContent).toContain('Actual human response without leaks');

      // Formatted bold rendered
      const strong = container.querySelector('strong');
      expect(strong?.textContent).toBe('highlight');
    });

    it('renders exact links to other papers as clickable external anchor tags', async () => {
      const linkSample = `Bạn có thể tham khảo [Reformer: The Efficient Transformer](https://arxiv.org/abs/2001.04451) [ext_1] hoặc link trực tiếp https://arxiv.org/abs/2205.14135.`;

      await act(async () => {
        root.render(
          <Answer
            answerBlocks={[{ text: linkSample, evidence_ids: ['ext_1'] }]}
            evidence={[
              {
                passage_id: 'ext_1',
                parent_passage_id: 'ext_1',
                rank: 1,
                score: 1.0,
                section_heading: 'External Paper: Reformer',
                section_path: 'External Scholarly Literature',
                text: 'Reformer paper abstract',
                locator: { xpath: 'https://arxiv.org/abs/2001.04451', element_id: 'arxiv:2001.04451' },
              },
            ]}
            onSelectEvidence={vi.fn()}
          />
        );
      });

      const links = container.querySelectorAll('a.external-paper-link');
      expect(links.length).toBe(2);
      expect(links[0].getAttribute('href')).toBe('https://arxiv.org/abs/2001.04451');
      expect(links[0].getAttribute('target')).toBe('_blank');
      expect(links[0].textContent).toBe('Reformer: The Efficient Transformer');
      expect(links[1].getAttribute('href')).toBe('https://arxiv.org/abs/2205.14135');
    });
  });

  describe('Conversation Persistence Across Tab Switching', () => {
    it('persists and restores conversation history from chrome.storage.local', async () => {
      const storageMock: Record<string, any> = {};
      const chromeMock = {
        storage: {
          local: {
            get: vi.fn(async (key: string) => ({ [key]: storageMock[key] })),
            set: vi.fn(async (items: Record<string, any>) => {
              Object.assign(storageMock, items);
            }),
            remove: vi.fn(async (key: string) => {
              delete storageMock[key];
            }),
          },
          session: {
            remove: vi.fn(async () => {}),
            set: vi.fn(async () => {}),
            get: vi.fn(async () => ({})),
          },
        },
      };
      vi.stubGlobal('chrome', chromeMock);

      const client = new ApiClient({ token: 'test' });
      vi.spyOn(client, 'createAgentRun').mockResolvedValue({
        run_id: 'run_persist_1',
        paper_id: 'paper_1',
        status: 'completed',
        answer_blocks: [{ text: 'Here is the persisted answer', evidence_ids: ['p1'] }],
      });

      let hook: any;
      function Harness({ canonicalUrl, paperId }: { canonicalUrl: string; paperId: string }) {
        hook = useAgentRun({
          client,
          paperId,
          canonicalUrl,
        });
        return <div>{hook.messages.length}</div>;
      }

      // Step 1: User asks question on Paper A
      await act(async () => {
        root.render(
          <Harness canonicalUrl="https://arxiv.org/html/1706.03762v7" paperId="paper_1" />
        );
      });
      await act(async () => {
        await hook.startRun('What is transformer?');
      });

      expect(hook.messages.length).toBe(2);
      expect(hook.messages[0].content).toBe('What is transformer?');
      expect(hook.messages[1].content).toBe('Here is the persisted answer');

      // Verify stored in chrome.storage.local
      expect(storageMock['semagist_chat_https://arxiv.org/html/1706.03762v7']).toBeDefined();
      expect(storageMock['semagist_chat_https://arxiv.org/html/1706.03762v7'].messages).toHaveLength(2);

      // Step 2: User navigates/switches to Paper B or other tab
      await act(async () => {
        root.render(
          <Harness canonicalUrl="https://arxiv.org/html/2312.00000v1" paperId="paper_2" />
        );
      });
      // Paper B has no chat yet
      expect(hook.messages.length).toBe(0);

      // Step 3: User switches BACK to Paper A
      await act(async () => {
        root.render(
          <Harness canonicalUrl="https://arxiv.org/html/1706.03762v7" paperId="paper_1" />
        );
      });

      // Hook restores Paper A's conversation from chrome.storage.local!
      expect(hook.messages.length).toBe(2);
      expect(hook.messages[0].content).toBe('What is transformer?');
      expect(hook.messages[1].content).toBe('Here is the persisted answer');

      // Step 4: User clicks New Conversation / Reset
      await act(async () => {
        hook.resetConversation();
      });
      expect(hook.messages.length).toBe(0);
      expect(storageMock['semagist_chat_https://arxiv.org/html/1706.03762v7']).toBeUndefined();

      vi.unstubAllGlobals();
    });

    it('renders external literature citations with link and without model badges', async () => {
      const answerBlocks = [
        {
          text: 'To extend the architecture for long sequences, Reformer introduces LSH attention [ext_reformer].',
          evidence_ids: ['ext_reformer'],
        },
      ];
      const evidence = [
        {
          passage_id: 'ext_reformer',
          parent_passage_id: 'ext_reformer',
          rank: 1,
          score: 0.95,
          section_heading: 'External Paper: Reformer',
          section_path: 'External Scholarly Literature',
          text: 'Reformer replaces dot-product attention with locality-sensitive hashing.',
          locator: {
            xpath: 'https://arxiv.org/abs/2001.04451',
            element_id: 'arxiv:2001.04451',
          },
          contributing_chunks: ['ext_reformer'],
          paper_id: 'arxiv:2001.04451',
        },
      ];

      const onSelect = vi.fn();
      const onJump = vi.fn();

      await act(async () => {
        root.render(
          <Answer
            answerBlocks={answerBlocks}
            evidence={evidence}
            onSelectEvidence={onSelect}
            onJump={onJump}
          />
        );
      });

      // Verify citation link
      const citationBtn = container.querySelector('.citation-link') as HTMLButtonElement;
      expect(citationBtn).not.toBeNull();
      expect(citationBtn.textContent).toBe('[1]');

      await act(async () => citationBtn.focus());
      const preview = document.querySelector('.citation-popover');
      expect(preview?.textContent).toContain('External Paper: Reformer');
      const link = preview?.querySelector('a') as HTMLAnchorElement;
      expect(link.href).toBe('https://arxiv.org/abs/2001.04451');
      await act(async () => citationBtn.click());
      expect(onSelect).toHaveBeenCalledWith('ext_reformer');
      expect(onJump).not.toHaveBeenCalled();
    });

    it('shows math in the answer without suggestions or search boilerplate', async () => {
      const follow = vi.fn();
      await act(async () =>
        root.render(
          <ConversationView
            messages={[
              {
                id: 'a1',
                role: 'assistant',
                timestamp: 0,
                status: 'partial',
                content: 'Occupancy loss explanation.',
                answerBlocks: [{ text: 'Occupancy loss and primitive count $\\mathcal{L}_K$ explanation.', evidence_ids: [] }],
                limitations:
                  'Not enough checked evidence to answer: missing equation. Bibliographic hits are abstract-only. Search queries checked: test query. This bounded search cannot establish field-wide novelty.',
                followUps: ['Loss occupancy và loss số lượng primitive $\\mathcal{L}_K$ khác nhau thế nào?'],
              },
            ]}
            onFollowUp={follow}
            onSelectEvidence={vi.fn()}
            onJump={vi.fn()}
            onSaveAnswer={vi.fn()}
            onRetry={vi.fn()}
            isBusy={false}
          />
        )
      );

      expect(container.textContent).not.toContain('Partially supported');
      expect(container.textContent).not.toContain('Search queries checked');
      expect(container.querySelector('.answer-limitations')).toBeNull();
      expect(container.querySelector('.follow-up-question')).toBeNull();
      expect(container.querySelector('.katex')).not.toBeNull();
    });

    it('renders interactive Like and Dislike buttons on completed answers', async () => {
      const onFeedback = vi.fn();
      await act(async () =>
        root.render(
          <ConversationView
            messages={[
              {
                id: 'run_vote_1_a',
                role: 'assistant',
                timestamp: 0,
                status: 'completed',
                content: 'Clear answer.',
                answerBlocks: [{ text: 'Clear supported answer.', evidence_ids: [] }],
                userFeedback: 'like',
              },
            ]}
            onFollowUp={vi.fn()}
            onSelectEvidence={vi.fn()}
            onJump={vi.fn()}
            onSaveAnswer={vi.fn()}
            onFeedback={onFeedback}
            onRetry={vi.fn()}
            isBusy={false}
          />
        )
      );

      const likeBtn = container.querySelector('button[aria-label="Helpful answer"]') as HTMLButtonElement;
      const dislikeBtn = container.querySelector('button[aria-label="Unhelpful answer"]') as HTMLButtonElement;
      expect(likeBtn.getAttribute('aria-pressed')).toBe('true');
      expect(dislikeBtn.getAttribute('aria-pressed')).toBe('false');
      await act(async () => dislikeBtn.click());
      expect(onFeedback).toHaveBeenCalledWith('run_vote_1_a', 'dislike');
    });

    it('keeps the paper title and omits suggested starter tasks', async () => {
      const onFollowUp = vi.fn();
      await act(async () =>
        root.render(
          <ConversationView
            paperTitle="Attention Is All You Need"
            arxivId="1706.03762"
            messages={[]}
            onFollowUp={onFollowUp}
            onJump={vi.fn()}
            onRetry={vi.fn()}
            isBusy={false}
          />
        )
      );

      const cards = container.querySelectorAll('.starter-mission-card');
      expect(cards.length).toBe(0);
      expect(container.querySelector('.starter-paper-id')?.textContent).toBe('1706.03762');

      expect(onFollowUp).not.toHaveBeenCalled();
    });

    it('supports editing a previous user question via the Edit action button', async () => {
      const onEditMessage = vi.fn();
      await act(async () =>
        root.render(
          <ConversationView
            messages={[
              { id: 'u1', role: 'user', content: 'Original question?', timestamp: 1 },
              {
                id: 'a1',
                role: 'assistant',
                content: 'Answer.',
                timestamp: 2,
                status: 'completed',
                answerBlocks: [{ text: 'Answer.', evidence_ids: [] }],
              },
            ]}
            onFollowUp={vi.fn()}
            onEditMessage={onEditMessage}
            onJump={vi.fn()}
            onRetry={vi.fn()}
            isBusy={false}
          />
        )
      );

      const editBtn = container.querySelector('button[aria-label="Edit question"]') as HTMLButtonElement;
      expect(editBtn).not.toBeNull();
      await act(async () => editBtn.click());
      expect(onEditMessage).toHaveBeenCalledWith(0, 'Original question?');
    });

    it('renders ComparePapersBar and enforces the 3-paper comparison limit', async () => {
      const onToggle = vi.fn();
      const onClear = vi.fn();
      const papers = [
        { paperId: 'p1', title: 'Paper One', arxivId: '2401.00001' },
        { paperId: 'p2', title: 'Paper Two', arxivId: '2401.00002' },
        { paperId: 'p3', title: 'Paper Three', arxivId: '2401.00003' },
        { paperId: 'p4', title: 'Paper Four', arxivId: '2401.00004' },
      ];

      await act(async () =>
        root.render(
          <ComparePapersBar
            papers={papers}
            selectedIds={['p1', 'p2', 'p3']}
            onToggle={onToggle}
            onClear={onClear}
          />
        )
      );

      expect(container.querySelector('.compare-papers-count')?.textContent).toBe('3/3');
      const optionButtons = container.querySelectorAll('.compare-paper-option') as NodeListOf<HTMLButtonElement>;
      expect(optionButtons[3].disabled).toBe(true);

      const clearBtn = container.querySelector('.compare-papers-clear-btn') as HTMLButtonElement;
      await act(async () => clearBtn.click());
      expect(onClear).toHaveBeenCalledTimes(1);
    });

    it('supports 4096-character prompts, clarification banner, and edit-cancel controls in Composer', async () => {
      const onCancelEdit = vi.fn();
      await act(async () =>
        root.render(
          <Composer
            onSend={vi.fn()}
            onStop={vi.fn()}
            isBusy={false}
            awaitingClarification={true}
            editingMessage={true}
            onCancelEdit={onCancelEdit}
          />
        )
      );

      const textarea = container.querySelector('textarea') as HTMLTextAreaElement;
      expect(textarea.maxLength).toBe(4096);
      expect(container.querySelector('.composer-box')?.classList.contains('is-clarification')).toBe(true);
      expect(container.querySelector('.composer-box')?.classList.contains('is-editing')).toBe(true);

      const cancelBtn = container.querySelector('button[aria-label="Cancel editing"]') as HTMLButtonElement;
      await act(async () => cancelBtn.click());
      expect(onCancelEdit).toHaveBeenCalledTimes(1);
    });

    it('renders a single visible fallback status in ActivityProgress when running with zero steps', async () => {
      await act(async () =>
        root.render(
          <ActivityProgress
            steps={[]}
            running={true}
            status="running"
            fallback="Sending images…"
          />
        )
      );
      const statusNodes = container.querySelectorAll('.research-progress-current[role="status"]');
      expect(statusNodes.length).toBe(1);
      expect(statusNodes[0].textContent).toContain('Sending images…');
      expect(container.querySelector('.research-progress-announcement')).toBeNull();
    });

    it('hides Sending images fallback in ConversationView while activeStep is Queued', async () => {
      await act(async () =>
        root.render(
          <ConversationView
            messages={[
              {
                id: 'u-img-1',
                role: 'user',
                content: 'Analyze image',
                attachments: [{ id: 'i1', name: 'fig.png', type: 'image/png', size: 100, dataUrl: 'data:image/png;base64,AA==' }],
                timestamp: 1,
              },
              {
                id: 'a-img-1',
                role: 'assistant',
                content: '',
                status: 'queued',
                isStreaming: true,
                timestamp: 2,
              },
            ]}
            onJump={vi.fn()}
            onRetry={vi.fn()}
            isBusy={true}
            activeStep="Queued · Waiting for another question to finish…"
          />
        )
      );
      expect(container.textContent).toContain('Queued · Waiting for another question to finish…');
      expect(container.textContent).not.toContain('Sending images…');
    });

    it('Composer drop stops propagation to parent wrapper and resets composing on blur', async () => {
      const parentDrop = vi.fn();
      const onSend = vi.fn();
      await act(async () =>
        root.render(
          <div onDrop={parentDrop}>
            <Composer onSend={onSend} onStop={vi.fn()} isBusy={false} draftText="Xin chào" />
          </div>
        )
      );
      const footer = container.querySelector('footer.composer-container') as HTMLElement;
      const dropEvent = new Event('drop', { bubbles: true, cancelable: true }) as any;
      dropEvent.dataTransfer = { files: [], items: [] };
      await act(async () => {
        footer.dispatchEvent(dropEvent);
      });
      expect(parentDrop).not.toHaveBeenCalled();

      const textarea = container.querySelector('textarea') as HTMLTextAreaElement;
      await act(async () => {
        textarea.focus();
        textarea.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }));
        textarea.blur();
      });
      await act(async () => {
        textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
      });
      expect(onSend).toHaveBeenCalledTimes(1);
    });

    it('useAgentRun does not abort an in-flight run when paperId transitions from null to overridePaperId', async () => {
      let resolveCreate: ((v: any) => void) | null = null;
      let aborted = false;
      const client = {
        createAgentRun: vi.fn((_req: any, signal?: AbortSignal) => {
          signal?.addEventListener('abort', () => { aborted = true; });
          return new Promise((resolve) => { resolveCreate = resolve; });
        }),
        cancelAgentRun: vi.fn(async () => ({})),
        streamAgentRun: vi.fn(),
        getAgentRun: vi.fn(),
      } as any;

      let latestHook: ReturnType<typeof useAgentRun> | null = null;
      const Harness: React.FC<{ pid: string | null }> = ({ pid }) => {
        latestHook = useAgentRun({
          client,
          paperId: pid,
          canonicalUrl: 'https://arxiv.org/abs/2401.00001v1',
          arxivId: '2401.00001',
        });
        return null;
      };

      await act(async () => {
        root.render(<Harness pid={null} />);
      });
      await act(async () => {
        void latestHook!.startRun('Explain Theorem 1', undefined, 'paper_override_1');
      });
      // Simulate React updating paperId prop from null -> 'paper_override_1' while createAgentRun is in flight.
      await act(async () => {
        root.render(<Harness pid="paper_override_1" />);
      });
      expect(aborted).toBe(false);
      expect(client.cancelAgentRun).not.toHaveBeenCalled();
      if (resolveCreate) {
        (resolveCreate as (v: any) => void)({ run_id: 'r1', status: 'completed', answer_blocks: [{ text: 'Done', evidence_ids: [] }], evidence: [] });
      }
    });
  });
});
