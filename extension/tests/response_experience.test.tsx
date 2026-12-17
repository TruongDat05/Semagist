/** @vitest-environment jsdom */
import {act} from 'react';
import {createRoot, type Root} from 'react-dom/client';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {ActivityProgress} from '../src/sidepanel/ActivityProgress';
import {Answer} from '../src/sidepanel/Answer';
import {tokenizeRevealChunks, useProgressiveDeepReveal, type ProgressiveRevealState} from '../src/sidepanel/useProgressiveDeepReveal';
import {activityStep, recordResearchStep, type ResearchStep} from '../src/api/research-progress';
(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
let element: HTMLDivElement, root: Root;
beforeEach(() => { element = document.createElement('div'); document.body.append(element); root = createRoot(element); });
afterEach(async () => { await act(async () => root.unmount()); element.remove(); });

it('opens real operations while running, collapses on completion, and restores actual timing without counting summaries', async () => {
  const ack: ResearchStep = {action_name: 'acknowledgment', event_type: 'acknowledgment', message: 'I’ll read the Figure 1 caption.', phase: 'completed', elapsed_ms: 150};
  const operation: ResearchStep = {action_name: 'retrieval', operation_id: 'r1', event_type: 'activity', message: 'Retrieving Figure 1 caption', phase: 'started', started_ms: 150, elapsed_ms: 150};
  await act(async () => root.render(<ActivityProgress running steps={[ack,operation]} />));
  expect(element.querySelector('details')?.open).toBe(true);
  expect(element.querySelector('.research-acknowledgment')?.textContent).toContain('Figure 1');
  const steps = recordResearchStep([ack,operation], {...operation, message: 'Found one caption', phase: 'completed', elapsed_ms: 2500, duration_ms: 2350});
  steps.push({action_name: 'completion', event_type: 'completion', message: 'Research finished', phase: 'completed', elapsed_ms: 3100});
  await act(async () => root.render(<ActivityProgress running={false} steps={steps} />));
  expect(element.querySelector('details')?.open).toBe(false);
  expect(element.querySelector('summary')?.textContent).toBe('Research completed · 3.1s');
  expect(element.querySelectorAll('li')).toHaveLength(1);
  expect(element.querySelector('li')?.textContent).toContain('2.4s');
  expect(activityStep({type: 'acknowledgment', state: 'acknowledgment', message: 'Caption first', elapsed_ms: 15}).event_type).toBe('acknowledgment');
});

it('never invents elapsed metrics for old history or calls an interrupted operation analyzed', async () => {
  await act(async () => root.render(<ActivityProgress running={false} status="cancelled" steps={[{action_name: 'retrieval', message: 'Retrieving caption', phase: 'started'}]} />));
  expect(element.querySelector('summary')?.textContent).toBe('Research stopped · 1 step');
  expect(element.textContent).not.toContain('seconds');
});

it('previews exact evidence on focus, dismisses with Escape, navigates on click, and leaves unknown citations unlinked', async () => {
  const onJump = vi.fn();
  const source = {passage_id: 'p1', parent_passage_id: 'p1', text: 'Exact supporting passage.', section_heading: 'Figure 1', section_path: 'Results', rank: 1, score: 1, locator: {element_id: 'p1'}, contributing_chunks: []};
  await act(async () => root.render(<Answer paperTitle="Source paper" answerBlocks={[{text: 'Finding [p1] with unknown [missing].', evidence_ids: ['p1','missing']}]} evidence={[source]} onJump={onJump} />));
  const trigger = element.querySelector<HTMLButtonElement>('.citation-link')!;
  expect(trigger.textContent).toBe('[1]');
  expect(element.querySelectorAll('.citation-link')).toHaveLength(1);
  await act(async () => trigger.focus());
  const popover = document.querySelector('.citation-popover')!;
  expect(popover.textContent).toContain('Source paper');
  expect(popover.querySelector('.citation-popover-quote')?.textContent).toBe(source.text);
  expect(popover.textContent).not.toContain('Page');
  await act(async () => document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})));
  expect(document.querySelector('.citation-popover')).toBeNull();
  await act(async () => trigger.click());
  expect(onJump).toHaveBeenCalledWith(source);
  expect(element.querySelector<HTMLDetailsElement>('.answer-references')?.open).toBe(false);
});

it('reveals deep research blocks progressively with reasoning pauses without a Show full affordance and completes cleanly', async () => {
  expect(tokenizeRevealChunks('Intro [S3.E1].\n\nNext section.')).toEqual([
    'Intro ',
    '[S3.E1]',
    '.\n\n',
    'Next ',
    'section.',
  ]);

  vi.useFakeTimers();
  try {
    let latestState: ProgressiveRevealState<{text: string; evidence_ids: string[]}> | null = null;
    const source = {passage_id: 'p1', parent_passage_id: 'p1', text: 'Evidence one.', section_heading: 'Intro', section_path: 'Intro', rank: 1, score: 1, locator: {element_id: 'p1'}, contributing_chunks: []};
    const source2 = {passage_id: 'p2', parent_passage_id: 'p2', text: 'Evidence two.', section_heading: 'Analysis', section_path: 'Analysis', rank: 2, score: 0.9, locator: {element_id: 'p2'}, contributing_chunks: []};
    function Harness({enabled, blocks}: {enabled: boolean; blocks: {text: string; evidence_ids: string[]}[]}) {
      const reveal = useProgressiveDeepReveal('run_deep_1', blocks, enabled);
      latestState = reveal;
      return (
        <Answer
          paperTitle="Source paper"
          answerBlocks={reveal.visibleBlocks}
          evidence={[source, source2]}
          isStreaming={reveal.isRevealing}
          activeStreamingBlockIndex={reveal.isRevealing ? reveal.activeBlockIndex : -1}
          isReasoningPause={reveal.isReasoningPause}
        />
      );
    }

    // First render while backend is still running (enabled=false, blocks=[]) for the same runKey
    await act(async () => root.render(<Harness enabled={false} blocks={[]} />));
    expect(latestState!.isRevealing).toBe(false);

    // Then blocks arrive (must STILL stream progressively, never dump full text at once, and expose no Show full button)
    await act(async () => root.render(
      <Harness
        enabled={true}
        blocks={[
          {text: 'Opening summary [p1].', evidence_ids: ['p1']},
          {text: 'Deeper analysis [p2].', evidence_ids: ['p2']},
        ]}
      />,
    ));
    expect(latestState!.isRevealing).toBe(true);
    expect(latestState!.visibleBlocks).toHaveLength(1);
    expect(latestState!.visibleBlocks[0].text.length).toBeLessThan('Opening summary [p1].'.length + 'Deeper analysis [p2].'.length);
    expect(element.querySelector('.pl-deep-reveal-status')).not.toBeNull();
    expect(element.querySelector('.pl-deep-reveal-skip')).toBeNull();
    expect(element.textContent).not.toContain('Show full');

    for (let step = 0; step < 12; step++) {
      await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    }
    expect(latestState!.isRevealing).toBe(false);
    expect(latestState!.visibleBlocks).toHaveLength(2);
    expect(latestState!.visibleBlocks[1].text).toBe('Deeper analysis [p2].');
    expect(element.querySelector('.pl-deep-reveal-status')).toBeNull();
    expect(element.querySelector('.answer-references-summary')?.textContent).toContain('2 references');
  } finally {
    vi.useRealTimers();
  }
});

it('shows live intermediate reasoning summary in ActivityProgress during deep research', async () => {
  const steps: ResearchStep[] = [
    {action_name: 'acknowledgment', event_type: 'acknowledgment', message: 'I will check Section 3 first.', phase: 'completed', elapsed_ms: 80},
    {action_name: 'retrieval', operation_id: 'r1', event_type: 'activity', message: 'Deep reasoning & drafting verified claims…', phase: 'started', started_ms: 100, elapsed_ms: 100},
    {action_name: 'evidence_summary', event_type: 'reasoning_summary', message: 'Retrieved 8 source passages: Method · Experiments.', phase: 'completed', elapsed_ms: 400},
  ];
  await act(async () => root.render(<ActivityProgress running liveReveal steps={steps} />));
  expect(element.querySelector('.research-live-insight')?.textContent).toContain('Retrieved 8 source passages');
});

it('renders math in the source preview while keeping plain text and invalid TeX', async () => {
  const source = {passage_id:'p1', parent_passage_id:'p1', text:'See $x^2$ and $\\invalidcmd$.', rank:1, score:1, section_heading:'', section_path:'', locator:{}, contributing_chunks:[]};
  await act(async () => root.render(<Answer answerBlocks={[{text:'Result [p1]', evidence_ids:['p1']}]} evidence={[source]} />));
  await act(async () => element.querySelector<HTMLButtonElement>('.citation-link')!.focus());
  const quote = document.querySelector('.citation-popover-quote')!;
  expect(quote.querySelector('.katex')).toBeTruthy();
  expect(quote.textContent).toContain('and $\\invalidcmd$.');
});
