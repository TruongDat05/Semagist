/** @vitest-environment jsdom */
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {expect, it} from 'vitest';
import {ActivityProgress} from '../src/sidepanel/ActivityProgress';
import {sortCitationIdsByPaperOrder} from '../src/api/research-evidence';

it('uses the durable completed result after a failed recovery step', async () => {
  const el = document.createElement('div'); document.body.append(el);
  const root = createRoot(el);
  try {
    await act(async () => root.render(<ActivityProgress running={false} status="completed" steps={[
      {action_name:'retrieval', message:'Source unavailable; alternate source used', phase:'failed', elapsed_ms:99600},
      {action_name:'completion', message:'Research finished', phase:'completed', elapsed_ms:99800},
    ]} />));
    expect(el.querySelector('summary')?.textContent).toBe('Research completed · 99.8s');
  } finally { await act(async () => root.unmount()); el.remove(); }
});

it('describes a partial checked answer without claiming cancellation', async () => {
  const el = document.createElement('div'); document.body.append(el);
  const root = createRoot(el);
  try {
    await act(async () => root.render(<ActivityProgress running={false} status="partial" steps={[
      {action_name:'audit0', message:'Checked available sources', phase:'completed', elapsed_ms:73000},
    ]} />));
    expect(el.querySelector('summary')?.textContent).toContain('partial answer');
    expect(el.querySelector('summary')?.textContent).not.toContain('stopped');
    expect(el.querySelector('.research-progress')?.getAttribute('data-status')).toBe('partial');
    expect(el.querySelector('.research-progress-done-icon.is-partial')).not.toBeNull();
  } finally { await act(async () => root.unmount()); el.remove(); }
});

it('folds completed acknowledgments into details and avoids duplicating active steps while open', async () => {
  const el = document.createElement('div'); document.body.append(el);
  const root = createRoot(el);
  try {
    await act(async () => root.render(<ActivityProgress running={true} steps={[
      {action_name:'acknowledgment', event_type:'acknowledgment', message:'Checking Section 2.', phase:'completed', elapsed_ms:50},
      {action_name:'searching_paper', operation_id:'s1', message:'Finding passages…', phase:'started', elapsed_ms:200},
    ]} />));
    expect(el.querySelector('.research-acknowledgment')).not.toBeNull();
    expect(el.querySelector('.research-progress-current')).toBeNull();

    await act(async () => root.render(<ActivityProgress running={false} status="failed" steps={[
      {action_name:'acknowledgment', event_type:'acknowledgment', message:'Checking Section 2.', phase:'completed', elapsed_ms:50},
      {action_name:'draft0', operation_id:'d0', message:'Timed out.', phase:'failed', elapsed_ms:45000},
    ]} />));
    expect(el.querySelector('.research-acknowledgment')).toBeNull();
    expect(el.querySelector('.research-acknowledgment-archived')?.textContent).toContain('Checking Section 2.');
    expect(el.querySelector('.research-progress')?.getAttribute('data-status')).toBe('failed');
  } finally { await act(async () => root.unmount()); el.remove(); }
});

it('orders citations from top of paper (Abstract/S1) down to Conclusion/Appendix and External', () => {
  const legacyEvidence = [
    {passage_id: 'pl-S6.p1.1', section_id: 'pl-S6', section_heading: '6 Conclusion', source_type: 'paper' as const},
    {passage_id: 'ext_42', section_id: null, section_heading: 'External paper', source_type: 'external' as const},
    {passage_id: 'pl-S1.p4.1', section_id: 'pl-S1', section_heading: '1 Introduction', source_type: 'paper' as const},
    {passage_id: 'pl-S3.SS1.p1.1', section_id: 'pl-S3.SS1', section_heading: '3.1 Setup', source_type: 'paper' as const},
    {passage_id: 'pl-abstract1.1', section_id: 'pl-abstract1', section_heading: 'Abstract', source_type: 'paper' as const},
    {passage_id: 'pl-Sx2.p1.1', section_id: 'pl-Sx2', section_heading: 'Acknowledgments', source_type: 'paper' as const},
  ];
  expect(
    sortCitationIdsByPaperOrder(
      ['pl-S6.p1.1', 'ext_42', 'pl-S1.p4.1', 'pl-S3.SS1.p1.1', 'pl-abstract1.1', 'pl-Sx2.p1.1'],
      legacyEvidence,
    ),
  ).toEqual(['pl-abstract1.1', 'pl-S1.p4.1', 'pl-S3.SS1.p1.1', 'pl-S6.p1.1', 'pl-Sx2.p1.1', 'ext_42']);

  const indexedEvidence = [
    {passage_id: 'p_late', locator: {paragraph_index: 42}, source_type: 'paper' as const},
    {passage_id: 'p_early', locator: {paragraph_index: 2}, source_type: 'paper' as const},
    {passage_id: 'p_mid', locator: {paragraph_index: 15}, source_type: 'paper' as const},
  ];
  expect(sortCitationIdsByPaperOrder(['p_late', 'p_early', 'p_mid'], indexedEvidence)).toEqual([
    'p_early',
    'p_mid',
    'p_late',
  ]);
});
