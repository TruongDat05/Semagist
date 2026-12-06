/** @vitest-environment jsdom */
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {expect, it} from 'vitest';
import {ActivityProgress} from '../src/sidepanel/ActivityProgress';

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
  } finally { await act(async () => root.unmount()); el.remove(); }
});
