import { useEffect, useRef, useState } from 'react';
import { progressMessage, type ResearchStep } from '../api/research-progress';
import { IconAlertTriangle, IconCheck, IconChevronDown, IconClose } from './Icons';
import './ActivityProgress.css';

interface ActivityProgressProps {
  steps?: ResearchStep[] | null;
  running: boolean;
  fallback?: string;
  status?: string;
  liveReveal?: boolean;
}

type ProgressTone = 'running' | 'completed' | 'partial' | 'failed' | 'stopped';

export function ActivityProgress({
  steps = [],
  running,
  fallback = 'Starting research…',
  status,
  liveReveal = false,
}: ActivityProgressProps) {
  const [expanded, setExpanded] = useState(running);
  const prevRunningRef = useRef<boolean>(running);
  const runStartRef = useRef<number | null>(running ? Date.now() : null);
  const [liveSeconds, setLiveSeconds] = useState<number>(0);
  const [ackChars, setAckChars] = useState<number>(0);

  useEffect(() => {
    if (prevRunningRef.current !== running) {
      setExpanded(running);
      prevRunningRef.current = running;
    }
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
  const tone: ProgressTone = running
    ? 'running'
    : finished
      ? 'completed'
      : status === 'partial'
        ? 'partial'
        : status === 'failed'
          ? 'failed'
          : 'stopped';
  const formatElapsed = (sec: number) => `${sec < 1 ? sec.toFixed(2) : sec.toFixed(1)}s`;
  const formatStepDuration = (ms: number) => (ms < 100 ? '<0.1s' : `${(ms / 1000).toFixed(1)}s`);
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

  const showFallbackStatus = running && activities.length === 0;
  const showCurrentFooter = running && ((!expanded && !showFallbackStatus) || (liveReveal && Boolean(summary)));

  return (
    <div className={`research-progress ${running ? 'is-running' : 'is-complete'} is-${tone}`} data-status={tone}>
      {running && acknowledgment && (
        <p className="research-acknowledgment">
          {displayedAck}
          {liveReveal && ackChars < ackMessage.length && (
            <span className="research-typing-caret" aria-hidden="true" />
          )}
        </p>
      )}
      <details
        className="research-progress-details"
        data-status={tone}
        open={expanded}
        onToggle={event => {
          const isOpen = event.currentTarget.open;
          if (isOpen !== expanded) setExpanded(isOpen);
        }}
      >
        <summary>
          {running ? (
            <span className="research-progress-spinner" aria-hidden="true" />
          ) : tone === 'partial' ? (
            <span className="research-progress-done-icon is-partial" aria-hidden="true">
              <IconAlertTriangle size={11} strokeWidth={2.2} />
            </span>
          ) : tone === 'failed' || tone === 'stopped' ? (
            <span className={`research-progress-done-icon is-${tone}`} aria-hidden="true">
              <IconClose size={10} strokeWidth={2.3} />
            </span>
          ) : (
            <span className="research-progress-done-icon is-completed" aria-hidden="true">
              <IconCheck size={11} strokeWidth={2.3} />
            </span>
          )}
          <span className="research-progress-summary-text">{summaryLabel}</span>
          {running && elapsed !== null && (
            <span className="research-progress-live-pill" aria-hidden="true">{elapsed.toFixed(1)}s</span>
          )}
          <IconChevronDown size={13} className="research-progress-chevron" aria-hidden="true" />
        </summary>
        {!running && acknowledgment && (
          <p className="research-acknowledgment-archived">{ackMessage}</p>
        )}
        {activities.length > 0 && <ol aria-label="Research activities">
          {activities.map((step, index) => (
            <li key={step.operation_id || index} data-phase={step.phase || 'pending'}>
              <span className={`research-progress-dot dot-${step.phase || 'pending'}`} aria-hidden="true">
                {step.phase === 'completed' ? <IconCheck size={10} /> : step.phase === 'started' && running ? <span className="research-progress-mini-spin" /> : step.phase === 'failed' ? <IconClose size={8} /> : null}
              </span>
              <span className="research-progress-step-msg">{progressMessage(step.message)}</span>
              <span className={`research-progress-phase is-${step.phase || 'pending'}`}>
                {step.phase === 'failed' ? 'Interrupted' : step.phase === 'started' ? (running ? 'Running' : 'Interrupted') : typeof step.duration_ms === 'number' ? formatStepDuration(step.duration_ms) : step.phase === 'completed' ? '' : ''}
              </span>
            </li>
          ))}
        </ol>}
        {summary && <p className="research-summary">{progressMessage(summary.message)}</p>}
      </details>
      {showFallbackStatus && (
        <div role="status" aria-live="polite" aria-atomic="true" className="research-progress-current">
          <span className="research-progress-current-step">{fallback}</span>
        </div>
      )}
      {running && !showFallbackStatus && (
        <div role="status" aria-live="polite" aria-atomic="true" className="research-progress-announcement">
          {progressMessage(latest.message)}
        </div>
      )}
      {showCurrentFooter && (
        <div aria-hidden="true" className="research-progress-current">
          {!expanded && !showFallbackStatus && (
            <span className="research-progress-current-step">{latest ? progressMessage(latest.message) : fallback}</span>
          )}
          {liveReveal && summary && (
            <span className="research-live-insight">{progressMessage(summary.message)}</span>
          )}
        </div>
      )}
    </div>
  );
}
