import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import {
  ACCOUNT_SESSION_KEY,
  AccountApiError,
  OAUTH_RETURN_PATH_KEY,
  SESSION_EXPIRED_EVENT,
  clearAccountSession,
  completeOAuth,
  consumePendingOAuthState,
  fetchAuthProviders,
  fetchCurrentUser,
  fetchTurnstileConfig,
  getAccountToken,
  getCachedAccountSession,
  loadStoredAccountSession,
  parseAuthUrlAction,
  persistAccountSession,
  readWebSessionSync,
  signoutAccount,
  syncWebSessionFromStorage,
  type AuthUser,
  type OAuthCompleteResponse,
  type OAuthIntent,
  type OAuthProvider,
  type OAuthProvidersResponse,
  type StoredAccountSession,
  type TurnstileConfig,
} from './account-api';
import { backendOrigin, inExtension } from './environment';
import { ensureDefaultLightForNewUser } from './storage';
import { ADMIN_REAUTH_EVENT, type AdminReauthRequest } from './admin-security';
import {
  AuthModal,
  AdminReauthDialog,
  AccountModal,
  ForcePasswordChangeModal,
  type AccountModalNotice,
  type AuthModalMode,
  type PendingOAuthEmailState,
  type PendingOAuthVerifyState,
} from './AuthDialogs';
import './auth.css';

export { getAccountToken };
export type { AuthUser, AuthModalMode };

export interface AuthContextValue {
  user: AuthUser | null;
  token: string | null;
  loading: boolean;
  authModalOpen: boolean;
  authMode: AuthModalMode;
  accountModalOpen: boolean;
  providers: OAuthProvidersResponse;
  openAuth: (mode?: AuthModalMode) => void;
  closeAuth: () => void;
  openAccount: () => void;
  closeAccount: () => void;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside an AuthProvider');
  }
  return ctx;
}

type StartupAuthTask =
  | { type: 'auth-mode'; mode: 'login' | 'register' | 'forgot' | 'verify' }
  | {
      type: 'complete';
      promise: Promise<OAuthCompleteResponse>;
      intent: OAuthIntent;
      provider: OAuthProvider;
      clientNonce: string;
    }
  | {
      type: 'error';
      message: string;
      intent: OAuthIntent;
    }
  | {
      type: 'reset';
      resetToken: string | null;
    };

function providerDisplayName(provider: OAuthProvider): string {
  return provider === 'google' ? 'Google' : 'GitHub';
}

function formatOAuthCallbackError(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed || trimmed === 'access_denied' || trimmed === 'cancelled') {
    return 'Sign-in was cancelled before completing.';
  }
  if (trimmed === 'provider_failed') {
    return 'Unable to sign in with that provider right now. Please try email sign-in or try again later.';
  }
  if (/uvicorn|fastapi|traceback|sqlite|sqlalchemy/i.test(trimmed)) {
    return 'Unable to complete sign-in with that provider right now. Please try again.';
  }
  return trimmed;
}

function stripUrlHash(): void {
  if (typeof window === 'undefined') return;
  try {
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
  } catch {
    // Ignore history errors in restricted frames.
  }
}

function stripResetSearchParam(): void {
  if (typeof window === 'undefined') return;
  try {
    const params = new URLSearchParams(window.location.search);
    if (!params.has('auth')) return;
    params.delete('auth');
    const nextSearch = params.toString();
    window.history.replaceState(
      null,
      '',
      `${window.location.pathname}${nextSearch ? `?${nextSearch}` : ''}`,
    );
  } catch {
    // Ignore history errors.
  }
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const initialSession = useMemo(() => getCachedAccountSession(), []);
  const [user, setUser] = useState<AuthUser | null>(initialSession?.user ?? null);
  const [token, setToken] = useState<string | null>(initialSession?.token ?? null);
  const [loading, setLoading] = useState<boolean>(true);
  const [adminReauth, setAdminReauth] = useState<AdminReauthRequest | null>(null);
  useEffect(() => {
    let current: AdminReauthRequest | null = null;
    setAdminReauth(null);
    const request = (event: Event) => {
      const detail = (event as CustomEvent<AdminReauthRequest>).detail;
      if (detail.token !== token || !user || !['admin', 'super_admin'].includes(user.role)) return;
      event.preventDefault();
      current = detail;
      setAdminReauth(detail);
    };
    window.addEventListener(ADMIN_REAUTH_EVENT, request);
    return () => { window.removeEventListener(ADMIN_REAUTH_EVENT, request); current?.reject(); };
  }, [token, user?.role]);

  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authMode, setAuthMode] = useState<AuthModalMode>('register');
  const [accountModalOpen, setAccountModalOpen] = useState(false);
  const [providers, setProviders] = useState<OAuthProvidersResponse>({
    google: false,
    github: false,
  });
  const [providersUnavailable, setProvidersUnavailable] = useState(false);
  const [turnstile, setTurnstile] = useState<TurnstileConfig>({
    enabled: false,
    site_key: '',
    configured: true,
  });

  const [resetToken, setResetToken] = useState<string | null>(null);
  const [pendingOAuthVerify, setPendingOAuthVerify] = useState<PendingOAuthVerifyState | null>(null);
  const [pendingOAuthEmail, setPendingOAuthEmail] = useState<PendingOAuthEmailState | null>(null);
  const [oauthErrorBanner, setOauthErrorBanner] = useState<string | null>(null);
  const [accountNotice, setAccountNotice] = useState<AccountModalNotice | null>(null);

  const startupParsedRef = useRef(false);
  const startupTaskRef = useRef<StartupAuthTask | null>(null);
  const providersLoadedRef = useRef(false);
  const turnstileLoadedRef = useRef(false);
  const authEpochRef = useRef(0);
  const tokenRef = useRef<string | null>(initialSession?.token ?? null);
  tokenRef.current = token;
  const startupAbortRef = useRef<AbortController | null>(null);
  const tabIdRef = useRef<string>(
    typeof globalThis.crypto?.randomUUID === 'function'
      ? globalThis.crypto.randomUUID()
      : `tab-${Math.random().toString(36).slice(2)}`,
  );
  const channelRef = useRef<BroadcastChannel | null>(null);
  const lastRevalidateAtRef = useRef(0);
  const revalidatingRef = useRef(false);

  // Fetch enabled OAuth providers and Turnstile config on mount and retry when modals open
  useEffect(() => {
    if (providersLoadedRef.current && turnstileLoadedRef.current) return;
    let active = true;
    const controller = new AbortController();
    if (!providersLoadedRef.current) {
      fetchAuthProviders(controller.signal)
        .then((result) => {
          if (!active) return;
          providersLoadedRef.current = true;
          setProvidersUnavailable(false);
          setProviders(result);
        })
        .catch((err) => {
          if (!active || (err instanceof DOMException && err.name === 'AbortError')) return;
          setProvidersUnavailable(true);
        });
    }
    if (!turnstileLoadedRef.current) {
      fetchTurnstileConfig(controller.signal)
        .then((result) => {
          if (!active) return;
          turnstileLoadedRef.current = true;
          setTurnstile(result);
        })
        .catch((err) => {
          if (!active || (err instanceof DOMException && err.name === 'AbortError')) return;
        });
    }
    return () => {
      active = false;
      controller.abort();
    };
  }, [authModalOpen, accountModalOpen]);

  // Restore session and consume any OAuth callback or password reset URL fragment
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    startupAbortRef.current = controller;
    const startEpoch = authEpochRef.current;
    const isStale = () => !active || authEpochRef.current !== startEpoch;

    if (!startupParsedRef.current && typeof window !== 'undefined') {
      startupParsedRef.current = true;
      const urlAction = parseAuthUrlAction(window.location.search, window.location.hash);

      if (urlAction?.kind === 'auth-mode') {
        startupTaskRef.current = { type: 'auth-mode', mode: urlAction.mode };
      } else if (urlAction?.kind === 'reset-password') {
        stripUrlHash();
        startupTaskRef.current = {
          type: 'reset',
          resetToken: urlAction.resetToken,
        };
      } else if (urlAction?.kind === 'oauth-callback') {
        stripUrlHash();
        const pending = consumePendingOAuthState();
        if (!pending || !urlAction.state || pending.state !== urlAction.state) {
          startupTaskRef.current = {
            type: 'error',
            message: 'Sign-in session expired or did not match. Please try again.',
            intent: pending?.intent ?? 'login',
          };
        } else if (urlAction.error !== undefined) {
          startupTaskRef.current = {
            type: 'error',
            message: formatOAuthCallbackError(urlAction.error),
            intent: pending.intent,
          };
        } else if (urlAction.ticket) {
          const ticket = urlAction.ticket;
          const promise = (async () => {
            const linkToken =
              pending.intent === 'link'
                ? (await loadStoredAccountSession())?.token ?? null
                : null;
            if (pending.intent === 'link' && !linkToken) {
              throw new AccountApiError(
                401,
                'Your session expired before account linking finished. Please sign in again.',
              );
            }
            return completeOAuth(
              { ticket, client_nonce: pending.client_nonce },
              linkToken,
            );
          })();
          startupTaskRef.current = {
            type: 'complete',
            promise,
            intent: pending.intent,
            provider: pending.provider,
            clientNonce: pending.client_nonce,
          };
        }
      }
    }

    async function runStartup() {
      const task = startupTaskRef.current;

      if (task?.type === 'auth-mode') {
        setAuthMode(task.mode);
        setAuthModalOpen(true);
        startupTaskRef.current = null;
      } else if (task?.type === 'reset') {
        setResetToken(task.resetToken);
        setAuthMode('reset');
        setAuthModalOpen(true);
        startupTaskRef.current = null;
      } else if (task?.type === 'error') {
        if (task.intent === 'link') {
          setAccountNotice({ tab: 'security', error: task.message });
          setAccountModalOpen(true);
        } else {
          setOauthErrorBanner(task.message);
          setAuthMode('login');
          setAuthModalOpen(true);
        }
        startupTaskRef.current = null;
      }

      let oauthAuthenticated = false;

      if (task?.type === 'complete') {
        try {
          const result = await task.promise;
          if (isStale()) return;
          startupTaskRef.current = null;

          if ('token' in result) {
            authEpochRef.current += 1;
            tokenRef.current = result.token;
            await persistAccountSession({ token: result.token, user: result.user });
            if (!active) return;
            setToken(result.token);
            setUser(result.user);
            oauthAuthenticated = true;

            if (task.intent === 'link') {
              setAccountNotice({
                tab: 'security',
                notice: `${providerDisplayName(task.provider)} account linked.`,
              });
              setAccountModalOpen(true);
              setAuthModalOpen(false);
            } else {
              setAuthModalOpen(false);
              try {
                const returnPath = window.sessionStorage.getItem(OAUTH_RETURN_PATH_KEY);
                if (returnPath && (returnPath.startsWith('/admin') || returnPath.startsWith('/workspace') || returnPath.startsWith('/checkout'))) {
                  window.sessionStorage.removeItem(OAUTH_RETURN_PATH_KEY);
                  window.history.replaceState(null, '', returnPath);
                  window.dispatchEvent(new PopStateEvent('popstate'));
                }
              } catch {
                // Ignore storage errors.
              }
              if (!result.user.must_change_password && result.user.onboarding_required) {
                ensureDefaultLightForNewUser(result.user.id);
                setAccountNotice(null);
                setAccountModalOpen(true);
              }
            }
          } else if ('verification_required' in result) {
            setPendingOAuthVerify({
              registrationId: result.registration_id,
              email: result.email,
              resendAfter: result.resend_after,
              otpLength: result.otp_length,
              message: result.message,
            });
            setAuthMode('verify');
            setAuthModalOpen(true);
          } else if ('email_required' in result) {
            setPendingOAuthEmail({
              ticket: result.oauth_ticket,
              clientNonce: task.clientNonce,
              message: result.message,
            });
            setAuthMode('oauth-email');
            setAuthModalOpen(true);
          }
        } catch (err) {
          if (isStale()) return;
          startupTaskRef.current = null;
          const message =
            err instanceof AccountApiError
              ? err.detail
              : 'Unable to complete provider sign-in right now. Please try again.';
          if (task.intent === 'link') {
            setAccountNotice({ tab: 'security', error: message });
            setAccountModalOpen(true);
          } else {
            setOauthErrorBanner(message);
            setAuthMode('login');
            setAuthModalOpen(true);
          }
        }
      }

      if (oauthAuthenticated) {
        if (active) setLoading(false);
        return;
      }

      if (isStale()) {
        if (active) setLoading(false);
        return;
      }

      try {
        const stored = await loadStoredAccountSession();
        if (isStale()) return;
        if (!stored) {
          setUser(null);
          setToken(null);
          setLoading(false);
          return;
        }
        setUser(null);
        setToken(null);

        try {
          const freshUser = await fetchCurrentUser(stored.token, controller.signal);
          if (isStale()) return;
          tokenRef.current = stored.token;
          setUser(freshUser);
          setToken(stored.token);
          await persistAccountSession({ token: stored.token, user: freshUser });
        } catch (err) {
          if (isStale() || (err instanceof DOMException && err.name === 'AbortError')) return;
          tokenRef.current = null;
          setUser(null);
          setToken(null);
          if (err instanceof AccountApiError && (err.status === 401 || err.status === 403)) {
            await clearAccountSession();
            if (isStale()) return;
            tokenRef.current = null;
            setUser(null);
            setToken(null);
          }
        }
      } finally {
        if (active && startupAbortRef.current === controller) {
          startupAbortRef.current = null;
        }
        if (active) setLoading(false);
      }
    }

    void runStartup();
    return () => {
      active = false;
      if (startupAbortRef.current === controller) {
        startupAbortRef.current = null;
      }
      controller.abort();
    };
  }, []);

  useEffect(() => {
    type Changes = Record<string, { newValue?: unknown; oldValue?: unknown }>;
    type Listener = (changes: Changes, area: string) => void;
    const storage = (
      globalThis as typeof globalThis & {
        chrome?: {
          storage?: {
            onChanged?: { addListener: (listener: Listener) => void; removeListener: (listener: Listener) => void };
          };
        };
      }
    ).chrome?.storage;
    if (!inExtension || !storage?.onChanged) return;
    let generation = 0;
    let disposed = false;
    const change = (changes: Changes, area: string) => {
      if (area !== 'local' || !changes[`${ACCOUNT_SESSION_KEY}:${backendOrigin}`]) return;
      const epoch = ++generation;
      void (async () => {
        const stored = await loadStoredAccountSession();
        if (disposed || epoch !== generation) return;
        if (!stored) {
          setUser(null);
          setToken(null);
          return;
        }
        try {
          const fresh = await fetchCurrentUser(stored.token);
          if (!disposed && epoch === generation) {
            setUser(fresh);
            setToken(stored.token);
          }
        } catch {
          if (!disposed && epoch === generation) {
            setUser(null);
            setToken(null);
          }
        }
      })();
    };
    storage.onChanged.addListener(change);
    return () => {
      disposed = true;
      generation++;
      storage.onChanged?.removeListener(change);
    };
  }, []);

  const openAuth = useCallback((mode: AuthModalMode = 'register') => {
    setOauthErrorBanner(null);
    setAuthMode(mode);
    setAuthModalOpen(true);
  }, []);

  const closeAuth = useCallback(() => {
    setAuthModalOpen(false);
    setOauthErrorBanner(null);
    setPendingOAuthVerify(null);
    setPendingOAuthEmail(null);
    if (authMode === 'reset') {
      setResetToken(null);
      stripResetSearchParam();
    }
  }, [authMode]);

  const openAccount = useCallback(() => {
    setAccountNotice(null);
    setAccountModalOpen(true);
  }, []);

  const closeAccount = useCallback(() => {
    if (user?.onboarding_required) return;
    setAccountModalOpen(false);
    setAccountNotice(null);
  }, [user?.onboarding_required]);

  const handleAuthenticated = useCallback(async (nextToken: string, nextUser: AuthUser) => {
    authEpochRef.current += 1;
    startupAbortRef.current?.abort();
    tokenRef.current = nextToken;
    await persistAccountSession({ token: nextToken, user: nextUser });
    try {
      channelRef.current?.postMessage({
        type: 'session',
        sender: tabIdRef.current,
        session: { token: nextToken, user: nextUser },
      });
    } catch {
      // Ignore BroadcastChannel postMessage failures.
    }
    setToken(nextToken);
    setUser(nextUser);
    setLoading(false);
    setAuthModalOpen(false);
    setOauthErrorBanner(null);
    setPendingOAuthVerify(null);
    setPendingOAuthEmail(null);
    setResetToken(null);
    stripResetSearchParam();
    if (nextUser.onboarding_required) {
      ensureDefaultLightForNewUser(nextUser.id);
      setAccountNotice(null);
      setAccountModalOpen(true);
    }
  }, []);

  const handleUserUpdated = useCallback(
    async (nextUser: AuthUser, nextToken?: string) => {
      const activeToken = nextToken ?? tokenRef.current;
      if (activeToken) {
        await persistAccountSession({ token: activeToken, user: nextUser });
        if (nextToken) {
          authEpochRef.current += 1;
          tokenRef.current = nextToken;
          setToken(nextToken);
        }
      }
      const wasOnboarding = Boolean(user?.onboarding_required);
      setUser(nextUser);
      if (wasOnboarding && !nextUser.onboarding_required) {
        setAccountModalOpen(false);
        setAccountNotice(null);
      }
    },
    [user?.onboarding_required],
  );

  const handleResetCompleted = useCallback(() => {
    authEpochRef.current += 1;
    startupAbortRef.current?.abort();
    tokenRef.current = null;
    setUser(null);
    setToken(null);
    setAccountModalOpen(false);
    void clearAccountSession();
    setResetToken(null);
    stripResetSearchParam();
  }, []);

  const applyLocalLogout = useCallback(async () => {
    authEpochRef.current += 1;
    startupAbortRef.current?.abort();
    const hadSession = Boolean(tokenRef.current);
    tokenRef.current = null;
    setAccountModalOpen(false);
    setAccountNotice(null);
    setAuthModalOpen(false);
    setAdminReauth(null);
    setUser(null);
    setToken(null);
    setLoading(false);
    await clearAccountSession();
    if (hadSession && typeof window !== 'undefined') {
      window.dispatchEvent(new Event('semagist-logged-out'));
    }
  }, []);

  const logout = useCallback(async () => {
    authEpochRef.current += 1;
    startupAbortRef.current?.abort();
    const activeToken = tokenRef.current;
    tokenRef.current = null;
    setAccountModalOpen(false);
    setAccountNotice(null);
    setAuthModalOpen(false);
    setAdminReauth(null);
    setUser(null);
    setToken(null);
    setLoading(false);
    await clearAccountSession();
    try {
      channelRef.current?.postMessage({ type: 'logout', sender: tabIdRef.current });
    } catch {
      // Ignore BroadcastChannel postMessage failures.
    }
    window.dispatchEvent(new Event('semagist-logged-out'));
    if (activeToken) {
      try {
        await signoutAccount(activeToken);
      } catch {
        // Local credentials are cleared regardless of network status.
      }
    }
  }, []);

  useEffect(() => {
    const applySyncedSession = (next: StoredAccountSession | null) => {
      if (!next) {
        void applyLocalLogout();
        return;
      }
      authEpochRef.current += 1;
      startupAbortRef.current?.abort();
      tokenRef.current = next.token;
      setToken(next.token);
      setUser(next.user);
    };

    const onStorage = (ev: StorageEvent) => {
      if (ev.key !== null && ev.key !== ACCOUNT_SESSION_KEY) return;
      const next = syncWebSessionFromStorage(ev.key === null ? null : ev.newValue);
      applySyncedSession(next);
    };
    window.addEventListener('storage', onStorage);

    let channel: BroadcastChannel | null = null;
    if (typeof BroadcastChannel !== 'undefined') {
      try {
        channel = new BroadcastChannel('semagist_auth_v1');
        channelRef.current = channel;
        channel.onmessage = (event: MessageEvent<{ type?: string; sender?: string; session?: unknown }>) => {
          const data = event.data;
          if (!data || data.sender === tabIdRef.current) return;
          if (data.type === 'logout') {
            syncWebSessionFromStorage(null);
            applySyncedSession(null);
          } else if (data.type === 'session' && data.session) {
            const next = syncWebSessionFromStorage(JSON.stringify(data.session));
            if (next) applySyncedSession(next);
          }
        };
      } catch {
        channel = null;
      }
    }

    return () => {
      window.removeEventListener('storage', onStorage);
      if (channelRef.current === channel) channelRef.current = null;
      channel?.close();
    };
  }, [applyLocalLogout]);

  useEffect(() => {
    if (typeof window === 'undefined' || inExtension) return;
    const syncOnFocus = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
      const activeToken = tokenRef.current;
      const webSession = readWebSessionSync();
      if (activeToken && !webSession) {
        void applyLocalLogout();
        return;
      }
      if (webSession && webSession.token !== activeToken) {
        authEpochRef.current += 1;
        startupAbortRef.current?.abort();
        const synced = syncWebSessionFromStorage(JSON.stringify(webSession));
        tokenRef.current = synced?.token ?? null;
        setToken(synced?.token ?? null);
        setUser(synced?.user ?? null);
        return;
      }
      if (!activeToken || revalidatingRef.current) return;
      const now = Date.now();
      if (now - lastRevalidateAtRef.current < 10_000) return;
      lastRevalidateAtRef.current = now;
      revalidatingRef.current = true;
      const epochAtStart = authEpochRef.current;
      void fetchCurrentUser(activeToken)
        .then((freshUser) => {
          if (authEpochRef.current !== epochAtStart || tokenRef.current !== activeToken) return;
          setUser(freshUser);
          void persistAccountSession({ token: activeToken, user: freshUser });
        })
        .catch((err) => {
          if (authEpochRef.current !== epochAtStart || tokenRef.current !== activeToken) return;
          if (err instanceof AccountApiError && (err.status === 401 || err.status === 403)) {
            void applyLocalLogout();
          }
        })
        .finally(() => {
          revalidatingRef.current = false;
        });
    };
    window.addEventListener('focus', syncOnFocus);
    document.addEventListener('visibilitychange', syncOnFocus);
    return () => {
      window.removeEventListener('focus', syncOnFocus);
      document.removeEventListener('visibilitychange', syncOnFocus);
    };
  }, [applyLocalLogout]);

  useEffect(() => {
    const expire = (event: Event) => {
      const failedToken = (event as CustomEvent<{ token?: string | null }>).detail?.token;
      if (!tokenRef.current) return;
      if (failedToken && failedToken !== tokenRef.current) return;
      void logout();
    };
    window.addEventListener(SESSION_EXPIRED_EVENT, expire);
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, expire);
  }, [logout]);

  const effectiveAccountModalOpen = Boolean(
    user && token && !user.must_change_password && (accountModalOpen || user.onboarding_required),
  );
  const forcePasswordChangeOpen = Boolean(user && token && user.must_change_password);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      token,
      loading,
      authModalOpen,
      authMode,
      accountModalOpen: effectiveAccountModalOpen,
      providers,
      openAuth,
      closeAuth,
      openAccount,
      closeAccount,
      logout,
    }),
    [
      user,
      token,
      loading,
      authModalOpen,
      authMode,
      effectiveAccountModalOpen,
      providers,
      openAuth,
      closeAuth,
      openAccount,
      closeAccount,
      logout,
    ],
  );

  return (
    <AuthContext.Provider value={value}>
      {children}
      {adminReauth && user && token && <AdminReauthDialog
        user={user} token={token}
        onVerified={() => { adminReauth.resolve(); setAdminReauth(null); }}
        onClose={() => { adminReauth.reject(); setAdminReauth(null); }}
        onSignIn={() => { adminReauth.reject(); setAdminReauth(null); openAuth('login'); }}
      />}
      {authModalOpen && (
        <AuthModal
          mode={authMode}
          providers={providers}
          providersUnavailable={providersUnavailable}
          turnstile={turnstile}
          initialResetToken={resetToken}
          initialOAuthVerify={pendingOAuthVerify}
          initialOAuthEmail={pendingOAuthEmail}
          initialErrorBanner={oauthErrorBanner}
          onChangeMode={(nextMode) => {
            if (nextMode !== 'reset') stripResetSearchParam();
            setOauthErrorBanner(null);
            setAuthMode(nextMode);
          }}
          onResetCompleted={handleResetCompleted}
          onClose={closeAuth}
          onAuthenticated={handleAuthenticated}
        />
      )}
      {effectiveAccountModalOpen && user && token && !forcePasswordChangeOpen && (
        <AccountModal
          user={user}
          token={token}
          providers={providers}
          initialNotice={accountNotice}
          onClose={closeAccount}
          onUpdated={handleUserUpdated}
          onLogout={logout}
        />
      )}
      {forcePasswordChangeOpen && user && token && (
        <ForcePasswordChangeModal
          user={user}
          token={token}
          onCompleted={handleAuthenticated}
          onLogout={logout}
        />
      )}
    </AuthContext.Provider>
  );
};
