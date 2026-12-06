import { useEffect, useRef, useState } from 'react';
import { progressMessage, type ResearchStep } from '../api/research-progress';
import { IconCheck, IconChevronDown } from './Icons';
import './ActivityProgress.css';

interface ActivityProgressProps {
  steps?: ResearchStep[] | null;
  running: boolean;
  fallback?: string;
  status?: string;
  liveReveal?: boolean;
}

export function ActivityProgress({
  steps = [],
  running,
  fallback = 'Starting research…',
  status,
  liveReveal = false,
}: ActivityProgressProps) {
  const [expanded, setExpanded] = useState(running);
  const runStartRef = useRef<number | null>(running ? Date.now() : null);
  const [liveSeconds, setLiveSeconds] = useState<number>(0);
  const [ackChars, setAckChars] = useState<number>(0);

  useEffect(() => {
    setExpanded(running);
    if (!running) {
      runStartRef.current = null;
      return;
    }
    const baseMs = Math.max(0, ...(steps || []).flatMap(s => (typeof s.elapsed_ms === 'number' ? [s.elapsed_ms] : [])));
    runStartRef.current = Date.now() - baseMs;
    setLiveSeconds(baseMs / 1000);
    const id = window.setInterval(() => {
      if (runStartRef.current != null) {
        setLiveSeconds(Math.max(0, (Date.now() - runStartRef.current) / 1000));
      }
    }, 100);
    return () => window.clearInterval(id);
  }, [running]);

  const acknowledgment = steps?.find(step => step.event_type === 'acknowledgment');
  const summary = steps?.find(step => step.event_type === 'reasoning_summary');
  const activities = steps?.filter(step => !['acknowledgment', 'reasoning_summary', 'completion'].includes(step.event_type || '')) || [];
  const active = activities.filter(step => step.phase === 'started');
  const latest = active[active.length - 1] || activities[activities.length - 1];
  const ackMessage = acknowledgment ? progressMessage(acknowledgment.message) : '';

  useEffect(() => {
    if (!ackMessage) {
      setAckChars(0);
      return;
    }
    const reduced =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!liveReveal || !running || reduced) {
      setAckChars(ackMessage.length);
      return;
    }
    setAckChars((prev) => (prev > 0 ? Math.min(prev, ackMessage.length) : 1));
  }, [ackMessage, liveReveal, running]);

  useEffect(() => {
    if (!liveReveal || !running || !ackMessage || ackChars >= ackMessage.length) return;
    const step = Math.max(2, Math.ceil(ackMessage.length / 26));
    const timer = window.setTimeout(() => {
      setAckChars((prev) => Math.min(ackMessage.length, prev + step));
    }, 18);
    return () => window.clearTimeout(timer);
  }, [liveReveal, running, ackMessage, ackChars]);

  if (!running && !steps?.length) return null;

  const times = (steps || []).flatMap(step => typeof step.elapsed_ms === 'number' ? [step.elapsed_ms] : []);
  const backendElapsed = times.length ? Math.max(...times) / 1000 : null;
  const elapsed = running
    ? (liveSeconds > 0 ? liveSeconds : backendElapsed)
    : backendElapsed;
  // A failed search/recovery step does not cancel a subsequently checked
  // answer. The persisted terminal result takes precedence over step phases.
  const finished = !running && (status === 'completed' ||
    (!status && !activities.some(step => step.phase === 'failed' || step.phase === 'started')));
  const formatElapsed = (sec: number) => `${sec < 1 ? sec.toFixed(2) : sec.toFixed(1)}s`;
  const timing = elapsed === null ? (activities.length ? ` · ${activities.length} ${activities.length === 1 ? 'step' : 'steps'}` : '') : ` · ${formatElapsed(elapsed)}`;
  const summaryLabel = running
    ? 'Researching'
    : `${finished ? 'Research completed'
      : status === 'partial' ? 'Research finished with partial answer'
      : status === 'failed' ? 'Research could not finish'
      : status && status !== 'cancelled' ? 'Research finished'
      : 'Research stopped'}${timing}`;

  const displayedAck =
    liveReveal && running && ackChars < ackMessage.length
      ? ackMessage.slice(0, Math.max(1, ackChars))
      : ackMessage;

  return (
    <div className={`research-progress ${running ? 'is-running' : 'is-complete'}`}>
      {acknowledgment && (
        <p className="research-acknowledgment">
          {displayedAck}
          {liveReveal && running && ackChars < ackMessage.length && (
            <span className="research-typing-caret" aria-hidden="true" />
          )}
        </p>
      )}
      <details className="research-progress-details" open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
        <summary>
          {running ? (
            <span className="research-progress-spinner" aria-hidden="true" />
          ) : (
            <span className="research-progress-done-icon" aria-hidden="true">
              <IconCheck size={11} />
            </span>
          )}
          <span className="research-progress-summary-text">{summaryLabel}</span>
          <IconChevronDown size={13} className="research-progress-chevron" aria-hidden="true" />
        </summary>
        {activities.length > 0 && <ol aria-label="Research activities">
          {activities.map((step, index) => (
            <li key={step.operation_id || index} data-phase={step.phase || 'pending'}>
              <span className={`research-progress-dot dot-${step.phase || 'pending'}`} aria-hidden="true">
                {step.phase === 'completed' ? <IconCheck size={10} /> : step.phase === 'started' && running ? <span className="research-progress-mini-spin" /> : null}
              </span>
              <span className="research-progress-step-msg">{progressMessage(step.message)}</span>
              <span className={`research-progress-phase is-${step.phase || 'pending'}`}>
                {step.phase === 'failed' ? 'Interrupted' : step.phase === 'started' ? (running ? 'Running' : 'Interrupted') : typeof step.duration_ms === 'number' ? `${(step.duration_ms / 1000).toFixed(1)}s` : step.phase === 'completed' ? '' : ''}
              </span>
            </li>
          ))}
        </ol>}
        {summary && <p className="research-summary">{progressMessage(summary.message)}</p>}
      </details>
      {running && <>
        <div role="status" aria-live="polite" aria-atomic="true" className="research-progress-announcement">{latest ? progressMessage(latest.message) : fallback}</div>
        <div aria-hidden="true" className="research-progress-current">
          <span>{latest ? progressMessage(latest.message) : fallback}</span>
          {liveReveal && summary && (
            <span className="research-live-insight">{progressMessage(summary.message)}</span>
          )}
          {elapsed !== null && <span className="research-progress-live-time">Researching · {elapsed.toFixed(1)}s</span>}
        </div>
      </>}
    </div>
  );
}
