export type ResearchPhase = 'started' | 'completed' | 'failed';
export type ResearchEventType = 'activity' | 'acknowledgment' | 'reasoning_summary' | 'evidence_verification' | 'answer_streaming' | 'completion';

export interface ResearchStep {
  step_index?: number;
  action_name: string;
  message: string;
  phase?: ResearchPhase | null;
  operation_id?: string | null;
  event_type?: ResearchEventType;
  started_ms?: number | null;
  elapsed_ms?: number | null;
  duration_ms?: number | null;
}

interface ActivityEvent {
  type?: string;
  state?: string;
  message?: string;
  phase?: ResearchPhase | null;
  operation_id?: string | null;
  event_type?: ResearchEventType;
  started_ms?: number | null;
  elapsed_ms?: number | null;
  duration_ms?: number | null;
}

export function isResearchEvent(event: {type: string}): boolean {
  return ['activity', 'acknowledgment', 'reasoning_summary', 'evidence_verification', 'answer_streaming', 'completion'].includes(event.type);
}

export function progressMessage(message: string | null | undefined): string {
  const clean = message?.trim();
  return clean && !/[{}<>]|research_plan|answer_blocks|tool_call|system_prompt/i.test(clean)
    ? clean
    : 'Research in progress…';
}

export function activityStep(event: ActivityEvent): ResearchStep {
  return {
    action_name: event.state || 'research',
    message: progressMessage(event.message),
    phase: event.phase,
    operation_id: event.operation_id,
    ...(event.event_type ? {event_type: event.event_type} : event.type && event.type !== 'activity' ? {event_type: event.type as ResearchEventType} : {}),
    ...(event.started_ms != null ? {started_ms: event.started_ms} : {}),
    ...(event.elapsed_ms != null ? {elapsed_ms: event.elapsed_ms} : {}),
    ...(event.duration_ms != null ? {duration_ms: event.duration_ms} : {}),
  };
}

export function recordResearchStep(steps: ResearchStep[], step: ResearchStep): ResearchStep[] {
  if (!step.operation_id) {
    const previous = steps[steps.length - 1];
    return previous?.action_name === step.action_name && previous.message === step.message
      ? steps
      : [...steps, step];
  }
  const index = steps.findIndex(previous => previous.operation_id === step.operation_id);
  if (index < 0) return [...steps, step];
  if (step.phase === 'started' && ['completed', 'failed'].includes(steps[index].phase || '')) return steps;
  return steps.map((previous, i) => i === index ? {...previous, ...step} : previous);
}

/** Merge per-block evidence without hiding the sources cited by earlier blocks. */
export function mergeStreamedEvidence<T extends {passage_id: string}>(existing: T[], incoming: T[]): T[] {
  return [...new Map([...existing, ...incoming].map(item => [item.passage_id, item])).values()];
}

export function isApprovedAnswerBlock<T extends {text: string; evidence_ids: string[]}>(event: {
  verified?: boolean;
  index?: number;
  block?: T;
}): event is {verified: true; index: number; block: T} {
  return event.verified === true && Number.isInteger(event.index) && event.index! >= 0 &&
    typeof event.block?.text === 'string' && Array.isArray(event.block.evidence_ids);
}
