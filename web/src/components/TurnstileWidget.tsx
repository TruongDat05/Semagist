import React, { useEffect, useRef, useState } from 'react';
import type { TurnstileConfig } from '../account-api';

const TURNSTILE_SCRIPT_SRC = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';

interface TurnstileRenderOptions {
  sitekey: string;
  action?: string;
  theme?: 'light' | 'dark' | 'auto';
  size?: 'normal' | 'compact' | 'flexible';
  callback?: (token: string) => void;
  'expired-callback'?: () => void;
  'timeout-callback'?: () => void;
  'error-callback'?: (errorCode?: string) => void;
}

interface TurnstileApi {
  render: (container: HTMLElement, options: TurnstileRenderOptions) => string;
  reset: (widgetId?: string) => void;
  remove: (widgetId?: string) => void;
}

declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

let scriptPromise: Promise<TurnstileApi> | null = null;

function ensureTurnstileScript(): Promise<TurnstileApi> {
  if (typeof window === 'undefined') {
    return Promise.reject(new Error('Turnstile requires a browser environment.'));
  }
  if (window.turnstile && typeof window.turnstile.render === 'function') {
    return Promise.resolve(window.turnstile);
  }
  if (scriptPromise) return scriptPromise;

  scriptPromise = new Promise<TurnstileApi>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(
      'script[data-semagist-turnstile="true"]',
    );
    const finishReady = () => {
      if (window.turnstile && typeof window.turnstile.render === 'function') {
        resolve(window.turnstile);
      } else {
        scriptPromise = null;
        reject(new Error('Verification widget failed to initialize.'));
      }
    };
    const finishError = () => {
      scriptPromise = null;
      reject(new Error('Unable to load human verification. Check your connection and retry.'));
    };

    if (existing) {
      existing.addEventListener('load', finishReady, { once: true });
      existing.addEventListener('error', finishError, { once: true });
      return;
    }

    const script = document.createElement('script');
    script.src = TURNSTILE_SCRIPT_SRC;
    script.async = true;
    script.defer = true;
    script.dataset.semagistTurnstile = 'true';
    script.addEventListener('load', finishReady, { once: true });
    script.addEventListener('error', finishError, { once: true });
    document.head.appendChild(script);
  });

  return scriptPromise;
}

function readDocumentTheme(): 'light' | 'dark' {
  if (typeof document === 'undefined') return 'light';
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

export type TurnstileAction = 'login' | 'register' | 'forgot_password' | 'resend_otp';

interface TurnstileWidgetProps {
  config: TurnstileConfig;
  action: TurnstileAction;
  resetKey?: number;
  compact?: boolean;
  onTokenChange: (token: string) => void;
}

type WidgetPhase = 'loading' | 'ready' | 'verified' | 'expired' | 'error';

export const TurnstileWidget: React.FC<TurnstileWidgetProps> = ({
  config,
  action,
  resetKey = 0,
  compact = false,
  onTokenChange,
}) => {
  const hostRef = useRef<HTMLDivElement>(null);
  const widgetIdRef = useRef<string | null>(null);
  const onTokenChangeRef = useRef(onTokenChange);
  onTokenChangeRef.current = onTokenChange;

  const [theme, setTheme] = useState<'light' | 'dark'>(readDocumentTheme);
  const [phase, setPhase] = useState<WidgetPhase>('loading');
  const [statusMessage, setStatusMessage] = useState<string>('Checking browser security...');
  const [retrySeed, setRetrySeed] = useState(0);

  useEffect(() => {
    if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') return;
    const observer = new MutationObserver(() => {
      setTheme(readDocumentTheme());
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!config.enabled || !config.configured || !config.site_key) {
      onTokenChangeRef.current('');
      return;
    }

    let cancelled = false;
    onTokenChangeRef.current('');
    setPhase('loading');
    setStatusMessage('Preparing verification...');

    ensureTurnstileScript()
      .then((api) => {
        if (cancelled || !hostRef.current) return;
        if (widgetIdRef.current) {
          try {
            api.remove(widgetIdRef.current);
          } catch {
            // Ignore stale widget removal errors.
          }
          widgetIdRef.current = null;
        }
        hostRef.current.innerHTML = '';
        widgetIdRef.current = api.render(hostRef.current, {
          sitekey: config.site_key,
          action,
          theme,
          size: 'flexible',
          callback: (nextToken: string) => {
            if (cancelled) return;
            onTokenChangeRef.current(nextToken);
            setPhase('verified');
            setStatusMessage('Security check completed.');
          },
          'expired-callback': () => {
            if (cancelled) return;
            onTokenChangeRef.current('');
            setPhase('expired');
            setStatusMessage('Verification expired. Refreshing...');
            if (widgetIdRef.current && window.turnstile) {
              try {
                window.turnstile.reset(widgetIdRef.current);
              } catch {
                setRetrySeed((prev) => prev + 1);
              }
            }
          },
          'timeout-callback': () => {
            if (cancelled) return;
            onTokenChangeRef.current('');
            setPhase('expired');
            setStatusMessage('Verification timed out. Refreshing...');
            if (widgetIdRef.current && window.turnstile) {
              try {
                window.turnstile.reset(widgetIdRef.current);
              } catch {
                setRetrySeed((prev) => prev + 1);
              }
            }
          },
          'error-callback': () => {
            if (cancelled) return;
            onTokenChangeRef.current('');
            setPhase('error');
            setStatusMessage('Verification failed. Please retry.');
          },
        });
        if (!cancelled) {
          setPhase((prev) => (prev === 'loading' ? 'ready' : prev));
          setStatusMessage((prev) =>
            prev === 'Preparing verification...' ? 'Complete the security check to continue.' : prev,
          );
        }
      })
      .catch((err) => {
        if (cancelled) return;
        onTokenChangeRef.current('');
        setPhase('error');
        setStatusMessage(
          err instanceof Error ? err.message : 'Unable to load human verification.',
        );
      });

    return () => {
      cancelled = true;
      if (widgetIdRef.current && window.turnstile) {
        try {
          window.turnstile.remove(widgetIdRef.current);
        } catch {
          // Ignore cleanup errors during unmount.
        }
        widgetIdRef.current = null;
      }
    };
  }, [config.enabled, config.configured, config.site_key, action, theme, retrySeed]);

  useEffect(() => {
    if (resetKey <= 0 || !config.enabled) return;
    onTokenChangeRef.current('');
    setPhase('ready');
    setStatusMessage('Please complete the security check again.');
    if (widgetIdRef.current && window.turnstile) {
      try {
        window.turnstile.reset(widgetIdRef.current);
      } catch {
        setRetrySeed((prev) => prev + 1);
      }
    }
  }, [resetKey, config.enabled]);

  if (!config.enabled) return null;

  if (!config.configured || !config.site_key) {
    return (
      <div className={`auth-turnstile-slot ${compact ? 'is-compact' : ''}`} data-turnstile-action={action}>
        <div className="auth-alert is-error" role="alert">
          <p className="auth-alert-body">
            Human verification is required but not configured on this server.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div
      className={`auth-turnstile-slot ${compact ? 'is-compact' : ''}`}
      data-turnstile-action={action}
      data-turnstile-theme={theme}
      data-turnstile-phase={phase}
    >
      <div className={`auth-turnstile-frame ${phase !== 'loading' ? 'is-ready' : ''}`}>
        {phase === 'loading' && (
          <div className="auth-turnstile-placeholder" aria-live="polite">
            <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
            <span>Loading security check...</span>
          </div>
        )}
        <div
          ref={hostRef}
          className="auth-turnstile-host"
          style={phase === 'loading' ? { position: 'absolute', opacity: 0, pointerEvents: 'none' } : undefined}
        />
      </div>
      <div
        className={`auth-turnstile-status ${
          phase === 'error' ? 'is-error' : phase === 'verified' ? 'is-ok' : ''
        }`}
        role="status"
        aria-live="polite"
      >
        <span>{statusMessage}</span>
        {phase === 'error' && (
          <button
            type="button"
            className="auth-turnstile-retry"
            onClick={() => setRetrySeed((prev) => prev + 1)}
          >
            Retry
          </button>
        )}
      </div>
    </div>
  );
};
