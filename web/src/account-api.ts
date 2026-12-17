import { apiUrl, backendOrigin, extensionSessionStorage, inExtension } from './environment.ts';
import { clearCatalogMemory } from './catalog-memory.ts';

export const ACCOUNT_SESSION_KEY = 'semagist_account_session_v1';
export const SESSION_EXPIRED_EVENT = 'semagist-session-expired';
export const OAUTH_PENDING_KEY = 'semagist_oauth_pending_v1';
export const OAUTH_RETURN_PATH_KEY = 'semagist_oauth_return_path_v1';

export type OAuthProvider = 'google' | 'github';
export type OAuthIntent = 'login' | 'link';
export type UserRole = 'user' | 'admin' | 'super_admin';

export interface ConnectedIdentity {
  provider: string;
  display_name: string;
  email: string;
  verified: boolean;
}

export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  phone: string;
  personal_info: string;
  research_interests: string;
  onboarding_required: boolean;
  has_password: boolean;
  providers: string[];
  connected_accounts?: ConnectedIdentity[];
  name_changed_at?: number | null;
  next_name_change_at?: number | null;
  role: UserRole;
  is_active: boolean;
  must_change_password: boolean;
  registration_method: string;
}

export interface StoredAccountSession {
  token: string;
  user: AuthUser;
}

export interface RegisterPayload {
  email: string;
  full_name: string;
  password: string;
  phone?: string;
  personal_info?: string;
  research_interests?: string;
  turnstile_token?: string;
}

export interface RegisterResponse {
  registration_id: string;
  email: string;
  message: string;
  resend_after: number;
  expires_in?: number;
  otp_length?: number;
}

export interface VerifyPayload {
  registration_id: string;
  code: string;
}

export interface VerifyResponse {
  verified: boolean;
  message?: string;
  token?: string;
  user?: AuthUser;
}

export interface ResendPayload {
  registration_id: string;
  turnstile_token?: string;
}

export interface LoginPayload {
  email: string;
  password: string;
  turnstile_token?: string;
}

export interface AuthenticatedLoginResponse {
  token: string;
  user: AuthUser;
}

export interface LoginVerificationResponse extends RegisterResponse {
  verification_required: true;
}

export type LoginResponse = AuthenticatedLoginResponse | LoginVerificationResponse;

export interface UpdateProfilePayload {
  full_name: string;
  phone?: string;
  personal_info?: string;
  research_interests: string;
}

export interface TurnstileConfig {
  enabled: boolean;
  site_key: string;
  configured: boolean;
}

export interface OAuthProvidersResponse {
  google: boolean;
  github: boolean;
}

export interface OAuthStartPayload {
  redirect_uri: string;
  client_nonce: string;
  intent: OAuthIntent;
}

export interface OAuthStartResponse {
  authorization_url: string;
  state: string;
}

export interface OAuthCompletePayload {
  ticket: string;
  client_nonce: string;
}

export type OAuthCompleteResponse =
  | {
      token: string;
      user: AuthUser;
    }
  | {
      registration_id: string;
      email: string;
      resend_after: number;
      otp_length?: number;
      verification_required: true;
      message?: string;
    }
  | {
      email_required: true;
      oauth_ticket: string;
      message?: string;
    };

export interface OAuthEmailPayload {
  ticket: string;
  client_nonce: string;
  email: string;
}

export interface ForgotPasswordPayload {
  email: string;
  turnstile_token?: string;
}

export interface ResetPasswordPayload {
  token: string;
  password: string;
}

export interface ChangePasswordPayload {
  current_password: string;
  password: string;
}

export interface ReauthenticatePayload {
  password: string;
}

export interface MessageResponse {
  ok?: boolean;
  message: string;
}

export interface OkResponse {
  ok: boolean;
}

export interface PendingOAuthState {
  state: string;
  client_nonce: string;
  provider: OAuthProvider;
  intent: OAuthIntent;
}

export type ParsedUrlAuthAction =
  | { kind: 'auth-mode'; mode: 'login' | 'register' | 'forgot' | 'verify' }
  | {
      kind: 'oauth-callback';
      state: string;
      ticket?: string;
      error?: string;
    }
  | {
      kind: 'reset-password';
      resetToken: string | null;
    };

export class AccountApiError extends Error {
  status: number;
  detail: string;
  retryAfter?: number;
  code?: string;

  constructor(status: number, detail: string, retryAfter?: number, code?: string) {
    super(detail);
    this.name = 'AccountApiError';
    this.status = status;
    this.detail = detail;
    this.retryAfter = retryAfter;
    this.code = code;
  }
}

function extensionStorageKey(): string {
  return inExtension ? `${ACCOUNT_SESSION_KEY}:${backendOrigin}` : ACCOUNT_SESSION_KEY;
}

function isValidAuthUser(value: unknown): value is AuthUser {
  if (!value || typeof value !== 'object') return false;
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.id === 'string' &&
    typeof candidate.email === 'string' &&
    typeof candidate.full_name === 'string'
  );
}

function normalizeUser(value: Partial<AuthUser> & Pick<AuthUser, 'id' | 'email' | 'full_name'>): AuthUser {
  const role: UserRole =
    value.role === 'super_admin' || value.role === 'admin' ? value.role : 'user';
  const connected_accounts: ConnectedIdentity[] = Array.isArray(value.connected_accounts)
    ? value.connected_accounts
        .filter((item): item is ConnectedIdentity => Boolean(item && typeof item === 'object' && typeof item.provider === 'string'))
        .map((item) => ({
          provider: String(item.provider),
          display_name: String(item.display_name ?? ''),
          email: String(item.email ?? ''),
          verified: Boolean(item.verified),
        }))
    : [];
  return {
    id: String(value.id),
    email: String(value.email),
    full_name: String(value.full_name ?? ''),
    phone: String(value.phone ?? ''),
    personal_info: String(value.personal_info ?? ''),
    research_interests: String(value.research_interests ?? ''),
    onboarding_required: Boolean(value.onboarding_required),
    has_password: typeof value.has_password === 'boolean' ? value.has_password : true,
    providers: Array.isArray(value.providers) ? value.providers.map(String) : [],
    connected_accounts,
    name_changed_at: typeof value.name_changed_at === 'number' ? value.name_changed_at : null,
    next_name_change_at: typeof value.next_name_change_at === 'number' ? value.next_name_change_at : null,
    role,
    is_active: typeof value.is_active === 'boolean' ? value.is_active : true,
    must_change_password: Boolean(value.must_change_password),
    registration_method: String(value.registration_method ?? 'email'),
  };
}

function parseStoredSession(raw: unknown): StoredAccountSession | null {
  try {
    const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
    if (!parsed || typeof parsed !== 'object') return null;
    const obj = parsed as Record<string, unknown>;
    if (typeof obj.token !== 'string' || !obj.token.trim()) return null;
    if (!isValidAuthUser(obj.user)) return null;
    return {
      token: obj.token.trim(),
      user: normalizeUser(obj.user),
    };
  } catch {
    return null;
  }
}

let memorySession: StoredAccountSession | null = null;

export function readWebSessionSync(): StoredAccountSession | null {
  if (typeof window === 'undefined' || inExtension) return null;
  try {
    if (window.localStorage) {
      const localRaw = window.localStorage.getItem(ACCOUNT_SESSION_KEY);
      if (localRaw) {
        const parsed = parseStoredSession(localRaw);
        if (parsed) return parsed;
      }
      return null;
    }
  } catch {
    // Ignore localStorage restrictions and fall back to sessionStorage.
  }
  try {
    const raw = window.sessionStorage?.getItem(ACCOUNT_SESSION_KEY);
    if (!raw) return null;
    return parseStoredSession(raw);
  } catch {
    return null;
  }
}

export function getCachedAccountSession(): StoredAccountSession | null {
  if (memorySession) return memorySession;
  const webSession = readWebSessionSync();
  if (webSession) memorySession = webSession;
  return memorySession;
}

export async function loadStoredAccountSession(): Promise<StoredAccountSession | null> {
  const storage = extensionSessionStorage();
  if (inExtension && storage) {
    try {
      const scopedKey = extensionStorageKey();
      const result = await storage.get(scopedKey);
      const parsed = parseStoredSession(result?.[scopedKey]);
      if (parsed) {
        memorySession = parsed;
        return parsed;
      }
      const direct = await storage.get(ACCOUNT_SESSION_KEY);
      const parsedDirect = parseStoredSession(direct?.[ACCOUNT_SESSION_KEY]);
      if (parsedDirect) {
        memorySession = parsedDirect;
        return parsedDirect;
      }
    } catch {
      return memorySession;
    }
    memorySession = null;
    return null;
  }

  const webSession = readWebSessionSync();
  if (webSession) {
    memorySession = webSession;
    return webSession;
  }
  return memorySession;
}

export async function persistAccountSession(session: StoredAccountSession): Promise<void> {
  const normalized: StoredAccountSession = {
    token: session.token,
    user: normalizeUser(session.user),
  };
  if (memorySession?.token !== normalized.token || memorySession?.user.id !== normalized.user.id) clearCatalogMemory();
  memorySession = normalized;
  const serialized = JSON.stringify(normalized);
  const storage = extensionSessionStorage();

  if (inExtension && storage) {
    try {
      await storage.set({
        [extensionStorageKey()]: serialized,
        [ACCOUNT_SESSION_KEY]: serialized,
      });
    } catch {
      // Keep memorySession active even if extension storage rejects.
    }
    return;
  }

  if (typeof window !== 'undefined') {
    try {
      window.localStorage?.setItem(ACCOUNT_SESSION_KEY, serialized);
    } catch {
      // Ignore localStorage restrictions.
    }
    try {
      window.sessionStorage?.setItem(ACCOUNT_SESSION_KEY, serialized);
    } catch {
      // Keep memorySession active if sessionStorage is restricted.
    }
  }
}

export function syncWebSessionFromStorage(rawValue: string | null): StoredAccountSession | null {
  if (typeof window !== 'undefined' && !inExtension) {
    try {
      window.sessionStorage?.removeItem(ACCOUNT_SESSION_KEY);
    } catch {
      // Ignore sessionStorage cleanup errors.
    }
  }
  if (!rawValue) {
    clearCatalogMemory();
    memorySession = null;
    return null;
  }
  const parsed = parseStoredSession(rawValue);
  if (!parsed) {
    clearCatalogMemory();
    memorySession = null;
    return null;
  }
  if (memorySession?.token !== parsed.token || memorySession?.user.id !== parsed.user.id) {
    clearCatalogMemory();
  }
  memorySession = parsed;
  return parsed;
}

export function notifySessionExpired(failedToken?: string | null): void {
  if (typeof window === 'undefined') return;
  const trimmed = typeof failedToken === 'string' ? failedToken.trim() : '';
  if (!trimmed) return;
  const activeToken = getCachedAccountSession()?.token;
  if (!activeToken || activeToken !== trimmed) return;
  window.dispatchEvent(new CustomEvent<{ token: string }>(SESSION_EXPIRED_EVENT, { detail: { token: trimmed } }));
}

export async function clearAccountSession(): Promise<void> {
  clearCatalogMemory();
  memorySession = null;
  const storage = extensionSessionStorage() as
    | (ReturnType<typeof extensionSessionStorage> & { remove?: (keys: string | string[]) => Promise<void> })
    | undefined;

  if (inExtension && storage) {
    try {
      if (typeof storage.remove === 'function') {
        await storage.remove([extensionStorageKey(), ACCOUNT_SESSION_KEY]);
      } else {
        await storage.set({
          [extensionStorageKey()]: '',
          [ACCOUNT_SESSION_KEY]: '',
        });
      }
    } catch {
      // Ignore storage cleanup errors.
    }
    return;
  }

  if (typeof window !== 'undefined') {
    try {
      window.localStorage?.removeItem(ACCOUNT_SESSION_KEY);
    } catch {
      // Ignore storage cleanup errors.
    }
    try {
      window.sessionStorage?.removeItem(ACCOUNT_SESSION_KEY);
    } catch {
      // Ignore storage cleanup errors.
    }
  }
}

/**
 * Shared async helper for main/catalogue/reader APIs to attach the active account bearer token.
 */
export async function getAccountToken(): Promise<string | null> {
  if (inExtension) return (await loadStoredAccountSession())?.token ?? null;
  const cached = getCachedAccountSession();
  if (cached?.token) return cached.token;
  const loaded = await loadStoredAccountSession();
  return loaded?.token ?? null;
}

export function generateClientNonce(): string {
  const bytes = new Uint8Array(36);
  if (typeof globalThis.crypto?.getRandomValues === 'function') {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    throw new Error('Secure browser randomness is unavailable. Open Semagist over HTTPS.');
  }
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function storePendingOAuthState(pending: PendingOAuthState): void {
  if (typeof window === 'undefined') return;
  window.sessionStorage.setItem(OAUTH_PENDING_KEY, JSON.stringify(pending));
}

export function consumePendingOAuthState(): PendingOAuthState | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = window.sessionStorage.getItem(OAUTH_PENDING_KEY);
    window.sessionStorage.removeItem(OAUTH_PENDING_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<PendingOAuthState>;
    if (
      typeof parsed.state !== 'string' ||
      !parsed.state ||
      typeof parsed.client_nonce !== 'string' ||
      parsed.client_nonce.length < 43 ||
      (parsed.provider !== 'google' && parsed.provider !== 'github') ||
      (parsed.intent !== 'login' && parsed.intent !== 'link')
    ) {
      return null;
    }
    return {
      state: parsed.state,
      client_nonce: parsed.client_nonce,
      provider: parsed.provider,
      intent: parsed.intent,
    };
  } catch {
    try {
      window.sessionStorage.removeItem(OAUTH_PENDING_KEY);
    } catch {
      // Ignore cleanup errors.
    }
    return null;
  }
}

export function parseAuthUrlAction(
  search: string,
  hash: string,
): ParsedUrlAuthAction | null {
  const hashParams = new URLSearchParams(hash.startsWith('#') ? hash.slice(1) : hash);
  const ticket = hashParams.get('oauth_ticket');
  const oauthError = hashParams.get('oauth_error');
  const state = hashParams.get('state');

  if (ticket !== null || oauthError !== null) {
    return {
      kind: 'oauth-callback',
      state: state ?? '',
      ...(ticket !== null ? { ticket } : {}),
      ...(oauthError !== null ? { error: oauthError } : {}),
    };
  }

  const searchParams = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search);
  const resetToken = hashParams.get('reset_token');
  if (searchParams.get('auth') === 'reset' || resetToken !== null) {
    return {
      kind: 'reset-password',
      resetToken: resetToken && resetToken.trim() ? resetToken.trim() : null,
    };
  }

  const mode = searchParams.get('auth');
  if (mode === 'login' || mode === 'register' || mode === 'forgot' || mode === 'verify') {
    return { kind: 'auth-mode', mode };
  }

  return null;
}

function sanitizeServerMessage(raw: string, status: number): string {
  const cleaned = raw.trim();
  const technicalLeak =
    /uvicorn|fastapi|traceback|sqlite|sqlalchemy|econnrefused|localhost:\d+|127\.0\.0\.1:\d+/i.test(cleaned);
  if (!cleaned || technicalLeak) {
    if (status === 503 || status === 502 || status === 504) {
      return 'This service is temporarily unavailable. Please try again in a moment.';
    }
    if (status === 401) {
      return 'Your session has expired or could not be verified. Please sign in again.';
    }
    return 'Unable to complete this request right now. Please try again.';
  }
  return cleaned;
}

async function readApiErrorMessage(res: Response) {
  let code: string | undefined;
  let raw = '';
  try {
    const body = (await res.json()) as { detail?: unknown; message?: unknown; error?: unknown };
    if (typeof body?.detail === 'string') {
      raw = body.detail;
    } else if (body?.detail && typeof body.detail === 'object' && !Array.isArray(body.detail)) {
      const obj = body.detail as { message?: unknown; code?: unknown };
      if (typeof obj.code === "string") code = obj.code;
      if (typeof obj.message === 'string') raw = obj.message;
    } else if (typeof body?.message === 'string') {
      raw = body.message;
    } else if (typeof body?.error === 'string') {
      raw = body.error;
    } else if (Array.isArray(body?.detail) && body.detail.length > 0) {
      const first = body.detail[0] as { msg?: unknown };
      if (typeof first?.msg === 'string') {
        raw = first.msg.replace(/^Value error,\s*/i, '');
      }
    }
  } catch {
    // Fall back to sanitized status messaging.
  }
  return { detail: sanitizeServerMessage(raw, res.status), code };
}

async function authRequest<T>(
  path: string,
  options: RequestInit & { token?: string | null } = {},
): Promise<T> {
  const { token, headers, ...rest } = options;
  let response: Response;
  try {
    response = await fetch(apiUrl(`/api/v1${path}`), {
      ...rest,
      headers: {
        Accept: 'application/json',
        ...(rest.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(headers ?? {}),
      },
    });
  } catch {
    throw new AccountApiError(
      0,
      'Unable to reach Semagist right now. Check your connection and try again.',
    );
  }

  if (!response.ok) {
    if (
      response.status === 401 &&
      token &&
      !path.startsWith('/auth/reauthenticate') &&
      !path.startsWith('/auth/change-password') &&
      !path.startsWith('/auth/signout')
    ) {
      notifySessionExpired(token);
    }
    const { detail, code } = await readApiErrorMessage(response);
    const retryHeader = response.headers.get('Retry-After');
    const retryParsed = retryHeader ? Number.parseInt(retryHeader, 10) : NaN;
    throw new AccountApiError(
      response.status,
      detail,
      Number.isFinite(retryParsed) && retryParsed > 0 ? retryParsed : undefined,
      code,
    );
  }

  return (await response.json()) as T;
}

export function registerAccount(payload: RegisterPayload): Promise<RegisterResponse> {
  return authRequest<RegisterResponse>('/auth/register', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function verifyRegistration(payload: VerifyPayload): Promise<VerifyResponse> {
  const result = await authRequest<VerifyResponse>('/auth/verify', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return {
    ...result,
    ...(result.user ? { user: normalizeUser(result.user) } : {}),
  };
}

export function resendVerification(payload: ResendPayload): Promise<RegisterResponse> {
  return authRequest<RegisterResponse>('/auth/resend', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function resendVerificationByEmail(payload: {
  email: string;
  turnstile_token?: string;
}): Promise<RegisterResponse> {
  return authRequest<RegisterResponse>('/auth/resend-by-email', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function loginAccount(payload: LoginPayload): Promise<LoginResponse> {
  const result = await authRequest<LoginResponse>('/auth/login', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  if ('verification_required' in result && result.verification_required) return result;
  const authenticated = result as AuthenticatedLoginResponse;
  return {
    token: authenticated.token,
    user: normalizeUser(authenticated.user),
  };
}

export async function fetchCurrentUser(token: string, signal?: AbortSignal): Promise<AuthUser> {
  const data = await authRequest<AuthUser | { user: AuthUser }>('/auth/me', {
    method: 'GET',
    token,
    signal,
  });
  const user = 'user' in data && data.user ? data.user : (data as AuthUser);
  return normalizeUser(user);
}

export async function updateCurrentUser(
  token: string,
  payload: UpdateProfilePayload,
): Promise<AuthUser> {
  const data = await authRequest<AuthUser | { user: AuthUser }>('/auth/me', {
    method: 'PUT',
    token,
    body: JSON.stringify(payload),
  });
  const user = 'user' in data && data.user ? data.user : (data as AuthUser);
  return normalizeUser(user);
}

export async function renameCurrentUser(
  token: string,
  full_name: string,
): Promise<AuthUser> {
  const data = await authRequest<AuthUser | { user: AuthUser }>('/auth/rename', {
    method: 'POST',
    token,
    body: JSON.stringify({ full_name }),
  });
  const user = 'user' in data && data.user ? data.user : (data as AuthUser);
  return normalizeUser(user);
}

export async function signoutAccount(token: string): Promise<void> {
  await authRequest<OkResponse>('/auth/signout', {
    method: 'POST',
    token,
    keepalive: true,
  });
}

export async function fetchTurnstileConfig(signal?: AbortSignal): Promise<TurnstileConfig> {
  const result = await authRequest<Partial<TurnstileConfig>>('/auth/turnstile', {
    method: 'GET',
    signal,
  });
  return {
    enabled: Boolean(result.enabled),
    site_key: typeof result.site_key === 'string' ? result.site_key : '',
    configured: result.configured === undefined ? true : Boolean(result.configured),
  };
}

export async function fetchAuthProviders(signal?: AbortSignal): Promise<OAuthProvidersResponse> {
  const result = await authRequest<Partial<OAuthProvidersResponse>>('/auth/providers', {
    method: 'GET',
    signal,
  });
  return {
    google: Boolean(result.google),
    github: Boolean(result.github),
  };
}

export function startOAuth(
  provider: OAuthProvider,
  payload: OAuthStartPayload,
  token?: string | null,
): Promise<OAuthStartResponse> {
  return authRequest<OAuthStartResponse>(`/auth/${provider}/start`, {
    method: 'POST',
    token: payload.intent === 'link' ? token : undefined,
    body: JSON.stringify(payload),
  });
}

export async function launchOAuthFlow(
  provider: OAuthProvider,
  intent: OAuthIntent,
  token?: string | null,
): Promise<void> {
  const client_nonce = generateClientNonce();
  const identity = (globalThis as typeof globalThis & { chrome?: { identity?: {
    getRedirectURL(path: string): string;
    launchWebAuthFlow(details: { url: string; interactive: boolean }): Promise<string | undefined>;
  } } }).chrome?.identity;
  if (inExtension && !identity) throw new AccountApiError(503, 'Chrome sign-in is unavailable. Reload the extension and try again.');
  const rawPathname = window.location.pathname || '/';
  const isSpecialRoute =
    rawPathname.startsWith('/admin') ||
    rawPathname === '/workspace' ||
    (rawPathname.startsWith('/workspace/') && !rawPathname.endsWith('index.html')) ||
    rawPathname === '/checkout' ||
    rawPathname.startsWith('/payment/');
  const normalizedPathname = isSpecialRoute ? '/' : rawPathname;
  const redirect_uri = inExtension && identity
    ? identity.getRedirectURL('oauth')
    : `${window.location.origin}${normalizedPathname}`;
  if (!inExtension && (isSpecialRoute || window.location.search)) {
    try {
      window.sessionStorage.setItem(OAUTH_RETURN_PATH_KEY, `${rawPathname}${window.location.search}`);
    } catch {
      // Ignore storage restriction errors.
    }
  }
  const result = await startOAuth(provider, { redirect_uri, client_nonce, intent }, token);
  let parsedUrl: URL;
  try {
    parsedUrl = new URL(result.authorization_url, window.location.origin);
  } catch {
    throw new AccountApiError(500, 'Invalid authorization redirect returned by server.');
  }
  const expectedOrigin = provider === 'google' ? 'https://accounts.google.com' : 'https://github.com';
  if (parsedUrl.origin !== expectedOrigin) {
    throw new AccountApiError(500, 'Unsupported authorization redirect protocol.');
  }
  storePendingOAuthState({
    state: result.state,
    client_nonce,
    provider,
    intent,
  });
  if (inExtension && identity) {
    let callback: string | undefined;
    try {
      callback = await identity.launchWebAuthFlow({ url: parsedUrl.toString(), interactive: true });
    } catch {
      consumePendingOAuthState();
      throw new AccountApiError(400, 'Sign-in was cancelled. Please try again.');
    }
    if (!callback || !callback.startsWith(redirect_uri + '#')) {
      consumePendingOAuthState();
      throw new AccountApiError(400, 'The sign-in response could not be verified.');
    }
    window.location.hash = new URL(callback).hash;
    window.location.reload();
  } else {
    window.location.assign(parsedUrl.toString());
  }
}

export async function completeOAuth(
  payload: OAuthCompletePayload,
  token?: string | null,
): Promise<OAuthCompleteResponse> {
  const result = await authRequest<OAuthCompleteResponse>('/auth/complete', {
    method: 'POST',
    token: token ?? undefined,
    body: JSON.stringify(payload),
  });
  if ('token' in result && result.user) {
    return {
      token: result.token,
      user: normalizeUser(result.user),
    };
  }
  return result;
}

export function submitOAuthEmail(payload: OAuthEmailPayload): Promise<RegisterResponse> {
  return authRequest<RegisterResponse>('/auth/oauth/email', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function forgotPassword(payload: ForgotPasswordPayload): Promise<MessageResponse> {
  return authRequest<MessageResponse>('/auth/forgot-password', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function resetPassword(payload: ResetPasswordPayload): Promise<MessageResponse> {
  return authRequest<MessageResponse>('/auth/reset-password', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function changePassword(
  token: string,
  payload: ChangePasswordPayload,
): Promise<AuthenticatedLoginResponse> {
  const result = await authRequest<AuthenticatedLoginResponse>('/auth/change-password', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
  return {
    token: result.token,
    user: normalizeUser(result.user),
  };
}

export function reauthenticateAccount(
  token: string,
  payload: ReauthenticatePayload,
): Promise<OkResponse> {
  return authRequest<OkResponse>('/auth/reauthenticate', {
    method: 'POST',
    token,
    body: JSON.stringify(payload),
  });
}
