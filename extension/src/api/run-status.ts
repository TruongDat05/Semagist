const TERMINAL_RUN_STATES = [
  'completed', 'partial', 'evidence_only', 'cancelled', 'failed', 'refused', 'needs_clarification',
] as const;

export type RunStatus = typeof TERMINAL_RUN_STATES[number] | 'queued' | 'running';

export function isTerminalRunStatus(status: string): boolean {
  return (TERMINAL_RUN_STATES as readonly string[]).includes(status);
}
