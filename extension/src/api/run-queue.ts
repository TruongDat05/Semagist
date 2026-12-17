// Only the per-user concurrency response is retryable. Quota errors stay terminal.
export const RUN_BUSY_MESSAGE = 'Research is busy. Wait for an active question to finish.';

export async function waitForRunSlot<T>(
  submit: () => Promise<T>, signal?: AbortSignal, onQueued?: () => void,
): Promise<T> {
  const expires = Date.now() + 180_000;
  for (;;) {
    signal?.throwIfAborted();
    try {
      return await submit();
    } catch (error) {
      const busy = error as Error & {status?: number; retrySeconds?: number};
      if (!signal || busy?.status !== 429 || busy.message !== RUN_BUSY_MESSAGE) throw error;
      const delay = Math.max(1, busy.retrySeconds || 5) * 1000 + Math.random() * 500;
      if (Date.now() + delay >= expires) throw error;
      signal.throwIfAborted();
      onQueued?.();
      await new Promise<void>((resolve, reject) => {
        const abort = () => { clearTimeout(timer); reject(signal.reason); };
        const timer = setTimeout(() => {
          signal.removeEventListener('abort', abort);
          resolve();
        }, delay);
        signal.addEventListener('abort', abort, {once: true});
        if (signal.aborted) abort();
      });
    }
  }
}
