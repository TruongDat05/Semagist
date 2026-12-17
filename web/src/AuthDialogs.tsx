import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { MotionConfig, motion } from 'motion/react';
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Briefcase,
  Check,
  CheckCircle2,
  Compass,
  Eye,
  EyeOff,
  GraduationCap,
  KeyRound,
  Link2,
  LogOut,
  MailCheck,
  Microscope,
  RefreshCw,
  ShieldCheck,
  Sun,
  Moon,
  UserRound,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import {
  AccountApiError,
  changePassword,
  forgotPassword,
  launchOAuthFlow,
  loginAccount,
  reauthenticateAccount,
  registerAccount,
  renameCurrentUser,
  resendVerification,
  resendVerificationByEmail,
  resetPassword,
  submitOAuthEmail,
  updateCurrentUser,
  verifyRegistration,
  type AuthUser,
  type OAuthProvider,
  type OAuthProvidersResponse,
  type TurnstileConfig,
} from './account-api';
import { BrandLogo } from './components/BrandMark';
import { TurnstileWidget } from './components/TurnstileWidget';
import { LanguageSelector, useI18n } from './i18n';
import { ensureDefaultLightForNewUser } from './storage';
import { GitHubMarkSvg, GoogleMarkSvg, OAuthButtons } from './OAuthButtons';
import type { ThemeMode } from './types';
import './account-experience.css';

export type AuthModalMode = 'register' | 'verify' | 'login' | 'forgot' | 'reset' | 'oauth-email';

export const AdminReauthDialog: React.FC<{
  user: AuthUser; token: string; onVerified: () => void; onClose: () => void; onSignIn: () => void;
}> = ({ user, token, onVerified, onClose, onSignIn }) => {
  const { t } = useI18n();
  const titleId = useId();
  const passwordId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useModalDialogBehavior(true, onClose, dialogRef, !busy);
  useEffect(() => { (inputRef.current ?? dialogRef.current?.querySelector<HTMLElement>('button'))?.focus(); }, []);
  const verify = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !password) return;
    setBusy(true);
    setError('');
    try {
      await reauthenticateAccount(token, { password });
      setPassword('');
      onVerified();
    } catch (err) {
      setError(err instanceof Error ? err.message : t('auth.adminReauth.error'));
      inputRef.current?.focus();
    } finally { setBusy(false); }
  };
  return <div className="auth-backdrop" role="presentation">
    <div ref={dialogRef} className="auth-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <div className="auth-dialog-header">
        <h2 id={titleId} className="auth-title">{t('auth.adminReauth.title')}</h2>
        <button type="button" className="auth-close-btn" aria-label={t('auth.closeDialogAria')} disabled={busy} onClick={onClose}><X size={18} /></button>
      </div>
      <form className="auth-form" onSubmit={verify}>
        <p className="auth-subtitle">{t('auth.adminReauth.description')}</p>
        {user.has_password ? <>
          <label htmlFor={passwordId}>{t('auth.adminReauth.password')}</label>
          <PasswordInput id={passwordId} name="admin_current_password" value={password} onChange={setPassword}
            inputRef={inputRef} autoComplete="current-password" placeholder={t('auth.adminReauth.placeholder')} required />
          {error && <p role="alert" className="auth-error-summary">{error}</p>}
          <button type="submit" className="auth-submit-btn" disabled={busy || !password}>{busy ? t('auth.adminReauth.busy') : t('auth.adminReauth.continue')}</button>
        </> : <>
          <p>{t('auth.adminReauth.provider')}</p>
          <button type="button" className="auth-submit-btn" onClick={onSignIn}>{t('auth.adminReauth.signIn')}</button>
        </>}
        <button type="button" className="auth-inline-link" onClick={onClose} disabled={busy}>{t('nb.cancel')}</button>
      </form>
    </div>
  </div>;
};

export interface PendingOAuthVerifyState {
  registrationId: string;
  email: string;
  resendAfter: number;
  otpLength?: number;
  message?: string;
}

export interface PendingOAuthEmailState {
  ticket: string;
  clientNonce: string;
  message?: string;
}

export interface AccountModalNotice {
  tab?: 'profile' | 'security';
  notice?: string;
  error?: string;
}

const SUGGESTED_INTERESTS = [
  'Large Language Models',
  'Retrieval & RAG',
  'Computer Vision',
  'Reinforcement Learning',
  'Interpretability',
  'Systems for ML',
  'NLP & Speech',
  'Multimodal AI',
  'AI Agents & Reasoning',
  'Robotics',
  'AI Safety & Alignment',
  'Theory & Optimization',
] as const;

const ONBOARDING_STEP_LABELS = ['About you', 'Your role', 'Interests'] as const;

function accountInitials(name: string, email: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (email[0] ?? '?').toUpperCase();
}

const ONBOARDING_ROLES = [
  { id: 'student', label: "Student (Undergraduate / Master's)", sub: 'University coursework & thesis research', Icon: GraduationCap },
  { id: 'phd', label: 'PhD Candidate / Postdoc', sub: 'Doctoral or postdoctoral research', Icon: BookOpen },
  { id: 'working', label: 'Working Professional', sub: 'Industry engineer, applied scientist, or PM', Icon: Briefcase },
  { id: 'faculty', label: 'Academic Researcher / Faculty', sub: 'Lab PI, lecturer, or research staff', Icon: Microscope },
  { id: 'other', label: 'Independent / Other', sub: 'Self-directed study or another background', Icon: Compass },
] as const;

const DEFAULT_PROVIDERS: OAuthProvidersResponse = { google: false, github: false };

const VERIFICATION_KEY = 'semagist_verification_pending_v1';
function readVerification(): { registrationId: string; email: string; flow: 'register' | 'oauth'; resendAt: number; expiresAt: number; otpLength?: number } | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(VERIFICATION_KEY) || 'null');
    if (value && typeof value.registrationId === 'string' && value.registrationId.length >= 40 &&
      typeof value.email === 'string' && (value.flow === 'register' || value.flow === 'oauth') &&
      typeof value.resendAt === 'number' && value.expiresAt > Date.now()) return value;
  } catch { /* Storage can be disabled by the browser. */ }
  return null;
}

function saveVerification(registrationId: string, email: string, flow: 'register' | 'oauth', resendAfter = 60, expiresIn = 300, otpLength = 6) {
  try {
    if (!registrationId) sessionStorage.removeItem(VERIFICATION_KEY);
    else sessionStorage.setItem(VERIFICATION_KEY, JSON.stringify({ registrationId, email, flow,
      resendAt: Date.now() + resendAfter * 1000, expiresAt: Date.now() + Math.max(60, expiresIn) * 1000, otpLength }));
  } catch { /* Verification continues in memory if storage is disabled. */ }
}

function isValidEmail(email: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email.trim());
}

function providerLabel(provider: OAuthProvider): string {
  return provider === 'google' ? 'Google' : 'GitHub';
}

function useModalDialogBehavior(
  open: boolean,
  onClose: () => void,
  dialogRef: React.RefObject<HTMLDivElement>,
  allowClose = true,
) {
  const openerRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const allowCloseRef = useRef(allowClose);
  allowCloseRef.current = allowClose;

  useEffect(() => {
    if (!open) return;
    openerRef.current = document.activeElement as HTMLElement | null;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (!allowCloseRef.current) return;
        e.preventDefault();
        onCloseRef.current();
        return;
      }
      if (e.key === 'Tab' && dialogRef.current) {
        const focusable = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((node) => node.getClientRects().length > 0);
        if (focusable.length === 0) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last?.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      document.body.style.overflow = prevOverflow;
      requestAnimationFrame(() => {
        if (openerRef.current && openerRef.current.isConnected) {
          openerRef.current.focus();
        }
      });
    };
  }, [open, dialogRef]);
}

interface PasswordInputProps {
  id: string;
  name: string;
  value: string;
  onChange: (value: string) => void;
  autoComplete: string;
  placeholder: string;
  inputRef?: React.RefObject<HTMLInputElement>;
  minLength?: number;
  required?: boolean;
  hasError?: boolean;
  describedBy?: string;
  onBlur?: () => void;
}

const PasswordInput: React.FC<PasswordInputProps> = ({
  id,
  name,
  value,
  onChange,
  autoComplete,
  placeholder,
  inputRef,
  minLength,
  required,
  hasError,
  describedBy,
  onBlur,
}) => {
  const { t } = useI18n();
  const [visible, setVisible] = useState(false);
  return (
    <div className="auth-password-wrap">
      <input
        ref={inputRef}
        id={id}
        name={name}
        type={visible ? 'text' : 'password'}
        autoComplete={autoComplete}
        minLength={minLength}
        required={required}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onBlur={onBlur}
        aria-invalid={hasError ? true : undefined}
        aria-describedby={describedBy}
        placeholder={placeholder}
        className={`auth-input auth-password-input ${hasError ? 'has-error' : ''}`}
      />
      <button
        type="button"
        className="auth-pw-toggle"
        onClick={() => setVisible((prev) => !prev)}
        aria-label={t(visible ? 'settings.hidePassword' : 'settings.showPassword')}
        aria-pressed={visible}
      >
        {visible ? (
          <EyeOff size={16} strokeWidth={1.75} aria-hidden="true" />
        ) : (
          <Eye size={16} strokeWidth={1.75} aria-hidden="true" />
        )}
      </button>
    </div>
  );
};

const DEFAULT_TURNSTILE: TurnstileConfig = {
  enabled: false,
  site_key: '',
  configured: true,
};

interface AuthModalProps {
  mode: AuthModalMode;
  onChangeMode: (mode: AuthModalMode) => void;
  onClose: () => void;
  onAuthenticated: (token: string, user: AuthUser) => Promise<void>;
  providers?: OAuthProvidersResponse;
  providersUnavailable?: boolean;
  turnstile?: TurnstileConfig;
  initialResetToken?: string | null;
  initialOAuthVerify?: PendingOAuthVerifyState | null;
  initialOAuthEmail?: PendingOAuthEmailState | null;
  initialErrorBanner?: string | null;
  onResetCompleted?: () => void;
}

type RegisterFieldName = 'full_name' | 'email' | 'password' | 'confirm_password';

export const AuthModal: React.FC<AuthModalProps> = ({
  mode,
  onChangeMode,
  onClose,
  onAuthenticated,
  providers = DEFAULT_PROVIDERS,
  providersUnavailable = false,
  turnstile = DEFAULT_TURNSTILE,
  initialResetToken = null,
  initialOAuthVerify = null,
  initialOAuthEmail = null,
  initialErrorBanner = null,
  onResetCompleted,
}) => {
  const { t, locale } = useI18n();
  const titleId = useId();
  const fieldIdPrefix = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const errorSummaryRef = useRef<HTMLDivElement>(null);

  const fullNameRef = useRef<HTMLInputElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const registerPasswordRef = useRef<HTMLInputElement>(null);
  const confirmPasswordRef = useRef<HTMLInputElement>(null);
  const otpInputRef = useRef<HTMLInputElement>(null);
  const loginEmailRef = useRef<HTMLInputElement>(null);
  const loginPasswordRef = useRef<HTMLInputElement>(null);
  const forgotEmailRef = useRef<HTMLInputElement>(null);
  const resetPasswordRef = useRef<HTMLInputElement>(null);
  const oauthEmailRef = useRef<HTMLInputElement>(null);

  useModalDialogBehavior(true, onClose, dialogRef);

  // Registration form fields (minimalist: name, email, password, confirm_password; phone & interests happen in onboarding)
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [confirmTouched, setConfirmTouched] = useState(false);
  const [regErrors, setRegErrors] = useState<Partial<Record<RegisterFieldName, string>>>({});
  const [regServerError, setRegServerError] = useState<string | null>(null);
  const [regSubmitting, setRegSubmitting] = useState(false);

  // Verification OTP state
  const storedVerification = useMemo(readVerification, []);
  const [verifyFlow, setVerifyFlow] = useState<'register' | 'oauth'>(
    initialOAuthVerify ? 'oauth' : storedVerification?.flow ?? 'register',
  );
  const [registrationId, setRegistrationId] = useState<string>(
    initialOAuthVerify?.registrationId ?? storedVerification?.registrationId ?? '',
  );
  const [pendingEmail, setPendingEmail] = useState<string>(initialOAuthVerify?.email ?? storedVerification?.email ?? '');
  const [verifyMessage, setVerifyMessage] = useState<string>(
    initialOAuthVerify?.message ?? '',
  );
  const [otpCode, setOtpCode] = useState('');
  const [otpLength, setOtpLength] = useState(initialOAuthVerify?.otpLength ?? storedVerification?.otpLength ?? 6);
  const [otpError, setOtpError] = useState<string | null>(null);
  const [verifySubmitting, setVerifySubmitting] = useState(false);
  const [resendSubmitting, setResendSubmitting] = useState(false);
  const [resendCountdown, setResendCountdown] = useState(
    initialOAuthVerify ? Math.max(1, Number(initialOAuthVerify.resendAfter) || 60)
      : Math.max(0, Math.ceil(((storedVerification?.resendAt ?? 0) - Date.now()) / 1000)),
  );
  const [otpExpiryMinutes, setOtpExpiryMinutes] = useState<number>(() =>
    storedVerification ? Math.max(1, Math.round((storedVerification.expiresAt - Date.now()) / 60_000)) : 5,
  );
  const [resendFeedback, setResendFeedback] = useState<string | null>(null);
  const [recoveryEmail, setRecoveryEmail] = useState('');
  const [recoverySubmitting, setRecoverySubmitting] = useState(false);

  // OAuth email completion state
  const [oauthTicket, setOauthTicket] = useState<string>(initialOAuthEmail?.ticket ?? '');
  const [oauthClientNonce, setOauthClientNonce] = useState<string>(
    initialOAuthEmail?.clientNonce ?? '',
  );
  const [oauthEmail, setOauthEmail] = useState('');
  const [oauthEmailError, setOauthEmailError] = useState<string | null>(null);
  const [oauthEmailSubmitting, setOauthEmailSubmitting] = useState(false);

  // Login state
  const [loginEmail, setLoginEmail] = useState('');
  const [loginPassword, setLoginPassword] = useState('');
  const [loginErrors, setLoginErrors] = useState<{ email?: string; password?: string }>({});
  const [loginServerError, setLoginServerError] = useState<string | null>(initialErrorBanner);
  const [verifiedBanner, setVerifiedBanner] = useState<string | null>(null);
  const [loginSubmitting, setLoginSubmitting] = useState(false);
  const [oauthLoadingProvider, setOauthLoadingProvider] = useState<OAuthProvider | null>(null);
  const [turnstileToken, setTurnstileToken] = useState('');
  const [turnstileResetKey, setTurnstileResetKey] = useState(0);

  const bumpTurnstileReset = () => {
    setTurnstileToken('');
    setTurnstileResetKey((prev) => prev + 1);
  };

  // Forgot & Reset password state
  const [forgotEmail, setForgotEmail] = useState('');
  const [forgotError, setForgotError] = useState<string | null>(null);
  const [forgotSuccess, setForgotSuccess] = useState<string | null>(null);
  const [forgotCode, setForgotCode] = useState<string>();
  const [forgotSubmitting, setForgotSubmitting] = useState(false);

  const [resetToken, setResetToken] = useState<string | null>(initialResetToken);
  const [resetNewPassword, setResetNewPassword] = useState('');
  const [resetError, setResetError] = useState<string | null>(null);
  const [resetSubmitting, setResetSubmitting] = useState(false);

  useEffect(() => {
    if (initialResetToken) setResetToken(initialResetToken);
  }, [initialResetToken]);

  useEffect(() => {
    if (!initialOAuthVerify) return;
    setVerifyFlow('oauth');
    setOtpLength(initialOAuthVerify.otpLength ?? 6);
    saveVerification(initialOAuthVerify.registrationId, initialOAuthVerify.email, 'oauth', initialOAuthVerify.resendAfter, 300, initialOAuthVerify.otpLength ?? 6);
    setRegistrationId(initialOAuthVerify.registrationId);
    setPendingEmail(initialOAuthVerify.email);
    setVerifyMessage(
      initialOAuthVerify.message ||
        `We sent a 6-digit verification code to ${initialOAuthVerify.email}.`,
    );
    setResendCountdown(Math.max(1, Number(initialOAuthVerify.resendAfter) || 60));
    setOtpCode('');
    setOtpError(null);
    setResendFeedback(null);
  }, [initialOAuthVerify]);

  useEffect(() => {
    if (!initialOAuthEmail) return;
    setOauthTicket(initialOAuthEmail.ticket);
    setOauthClientNonce(initialOAuthEmail.clientNonce);
    setOauthEmailError(null);
  }, [initialOAuthEmail]);

  useEffect(() => {
    if (initialErrorBanner) setLoginServerError(initialErrorBanner);
  }, [initialErrorBanner]);

  // Focus primary input when switching modes
  useEffect(() => {
    setTurnstileToken('');
    const timer = window.setTimeout(() => {
      if (mode === 'register') fullNameRef.current?.focus();
      else if (mode === 'verify') otpInputRef.current?.focus();
      else if (mode === 'oauth-email') oauthEmailRef.current?.focus();
      else if (mode === 'forgot') forgotEmailRef.current?.focus();
      else if (mode === 'reset') resetPasswordRef.current?.focus();
      else if (mode === 'login') {
        if (loginEmail.trim()) loginPasswordRef.current?.focus();
        else loginEmailRef.current?.focus();
      }
    }, 30);
    return () => window.clearTimeout(timer);
  }, [mode]); // eslint-disable-line react-hooks/exhaustive-deps

  // Resend countdown timer
  useEffect(() => {
    if (resendCountdown <= 0) return;
    const interval = window.setInterval(() => {
      setResendCountdown((prev) => (prev > 1 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(interval);
  }, [resendCountdown]);

  const handleOAuthStart = async (provider: OAuthProvider) => {
    setOauthLoadingProvider(provider);
    setLoginServerError(null);
    setRegServerError(null);
    try {
      await launchOAuthFlow(provider, 'login');
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : `Unable to start ${providerLabel(provider)} sign-in right now.`;
      if (mode === 'register') setRegServerError(message);
      else setLoginServerError(message);
      setOauthLoadingProvider(null);
    }
  };

  const handleRegisterSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setRegServerError(null);

    const nextErrors: Partial<Record<RegisterFieldName, string>> = {};
    if (!fullName.trim()) {
      nextErrors.full_name = 'Enter your full name.';
    } else if (fullName.trim().length < 2) {
      nextErrors.full_name = 'Enter at least 2 characters for your full name.';
    }
    if (!email.trim()) {
      nextErrors.email = 'Enter your email address.';
    } else if (!isValidEmail(email)) {
      nextErrors.email = 'Enter a valid email address (for example, email@example.com).';
    }
    if (!password) {
      nextErrors.password = 'Create a password with at least 12 characters.';
    } else if (password.length < 12) {
      nextErrors.password = `Use at least 12 characters (${12 - password.length} more needed).`;
    }
    if (!confirmPassword) {
      nextErrors.confirm_password = t('auth.confirmPasswordRequired');
    } else if (confirmPassword !== password) {
      nextErrors.confirm_password = t('auth.passwordMismatch');
    }

    if (Object.keys(nextErrors).length > 0) {
      setRegErrors(nextErrors);
      requestAnimationFrame(() => errorSummaryRef.current?.focus());
      return;
    }

    setRegErrors({});
    if (turnstile.enabled && (!turnstile.configured || !turnstileToken)) {
      setRegServerError(
        !turnstile.configured
          ? 'Human verification is required but not configured on this server.'
          : 'Please complete the security check before creating your account.',
      );
      return;
    }

    setRegSubmitting(true);
    try {
      const response = await registerAccount({
        email: email.trim(),
        full_name: fullName.trim(),
        password,
        ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
      });

      setVerifyFlow('register');
      const expiresIn = Number(response.expires_in) || 300;
      const digits = response.otp_length ?? 6;
      setOtpLength(digits);
      saveVerification(response.registration_id, response.email || email.trim(), 'register', response.resend_after, expiresIn, digits);
      setOtpExpiryMinutes(Math.max(1, Math.round(expiresIn / 60)));
      setRegistrationId(response.registration_id);
      setPendingEmail(response.email || email.trim());
      setVerifyMessage(
        response.message || `We sent a 6-digit verification code to ${response.email || email.trim()}.`,
      );
      setResendCountdown(Math.max(1, Number(response.resend_after) || 60));
      setOtpCode('');
      setOtpError(null);
      setResendFeedback(null);
      onChangeMode('verify');
    } catch (err) {
      if (err instanceof AccountApiError && err.retryAfter) {
        setResendCountdown(err.retryAfter);
      }
      const message =
        err instanceof AccountApiError
          ? err.detail
          : 'We could not send your verification code right now. Please try again.';
      setRegServerError(message);
      if (turnstile.enabled) bumpTurnstileReset();
    } finally {
      setRegSubmitting(false);
    }
  };

  const handleVerifySubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!registrationId) {
      await handleResendByEmail();
      return;
    }
    if (verifySubmitting) return;
    setOtpError(null);
    setResendFeedback(null);

    const normalizedCode = otpCode.replace(/\D/g, '');
    if (normalizedCode.length !== otpLength) {
      setOtpError(t('auth.verifyCodeRequired', { digits: otpLength }));
      otpInputRef.current?.focus();
      return;
    }

    setVerifySubmitting(true);
    try {
      const result = await verifyRegistration({
        registration_id: registrationId,
        code: normalizedCode,
      });
      if (!result.verified) {
        setOtpError(result.message || 'Verification could not be completed. Check the code and try again.');
        return;
      }

      saveVerification('', '', 'register');
      setRegistrationId('');

      if (result.token && result.user) {
        ensureDefaultLightForNewUser(result.user.id);
        await onAuthenticated(result.token, result.user);
        return;
      }

      setLoginEmail(pendingEmail || email.trim());
      setLoginPassword('');
      setLoginErrors({});
      setLoginServerError(null);
      setVerifiedBanner(
        result.message ||
          `Email verified for ${pendingEmail || email.trim()}. Sign in below to enter your workspace.`,
      );
      onChangeMode('login');
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : 'Unable to verify that code right now. Please check it and try again.';
      setOtpError(message);
      otpInputRef.current?.focus();
    } finally {
      setVerifySubmitting(false);
    }
  };

  const handleResendByEmail = async () => {
    if (resendCountdown > 0 || recoverySubmitting) return;
    const cleaned = recoveryEmail.trim();
    if (!cleaned || !isValidEmail(cleaned)) {
      setOtpError('Enter the email address you registered with to receive a fresh 6-digit code.');
      return;
    }
    setOtpError(null);
    setResendFeedback(null);
    if (turnstile.enabled && (!turnstile.configured || !turnstileToken)) {
      setOtpError(
        !turnstile.configured
          ? 'Human verification is required but not configured on this server.'
          : 'Please complete the security check before requesting a verification code.',
      );
      return;
    }
    setRecoverySubmitting(true);
    try {
      const response = await resendVerificationByEmail({
        email: cleaned,
        ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
      });
      const expiresIn = Number(response.expires_in) || 300;
      const digits = response.otp_length ?? 6;
      setOtpLength(digits);
      saveVerification(response.registration_id, response.email || cleaned, 'register', response.resend_after, expiresIn, digits);
      setOtpExpiryMinutes(Math.max(1, Math.round(expiresIn / 60)));
      setVerifyFlow('register');
      setRegistrationId(response.registration_id);
      setPendingEmail(response.email || cleaned);
      setVerifyMessage(response.message || `If this address is pending verification, we sent a fresh code to ${cleaned}.`);
      setResendCountdown(Math.max(1, Number(response.resend_after) || 60));
      setResendFeedback(response.message || `Check ${cleaned} for your 6-digit code.`);
    } catch (err) {
      if (err instanceof AccountApiError && err.retryAfter) {
        setResendCountdown(err.retryAfter);
      }
      const message =
        err instanceof AccountApiError
          ? err.detail
          : 'We could not send a verification code right now. Please try again.';
      setOtpError(message);
    } finally {
      if (turnstile.enabled) bumpTurnstileReset();
      setRecoverySubmitting(false);
    }
  };

  const handleResendCode = async () => {
    if (resendCountdown > 0 || resendSubmitting || !registrationId) return;
    setOtpError(null);
    setResendFeedback(null);
    if (turnstile.enabled && (!turnstile.configured || !turnstileToken)) {
      setOtpError(
        !turnstile.configured
          ? 'Human verification is required but not configured on this server.'
          : 'Please complete the security check before requesting a new code.',
      );
      return;
    }
    setResendSubmitting(true);
    try {
      const response = await resendVerification({
        registration_id: registrationId,
        ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
      });
      const expiresIn = Number(response.expires_in) || 300;
      const digits = response.otp_length ?? 6;
      setOtpLength(digits);
      saveVerification(registrationId, response.email || pendingEmail, verifyFlow, response.resend_after, expiresIn, digits);
      setOtpExpiryMinutes(Math.max(1, Math.round(expiresIn / 60)));
      setResendCountdown(Math.max(1, Number(response.resend_after) || 60));
      setResendFeedback(response.message || `A fresh 6-digit code was sent to ${response.email}.`);
    } catch (err) {
      if (err instanceof AccountApiError && err.status === 400) {
        // Another tab may have replaced this browser's pending challenge.
        saveVerification('', '', 'register');
        setRegistrationId('');
        setRecoveryEmail(pendingEmail);
        setOtpCode('');
        setVerifyMessage(t('auth.codeRecoveryHelp'));
      }
      if (err instanceof AccountApiError && err.retryAfter) {
        setResendCountdown(err.retryAfter);
      }
      const message =
        err instanceof AccountApiError
          ? err.detail
          : 'We could not resend the verification email right now. Please try again shortly.';
      setOtpError(message);
    } finally {
      if (turnstile.enabled) bumpTurnstileReset();
      setResendSubmitting(false);
    }
  };

  const handleOAuthEmailSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setOauthEmailError(null);

    if (!oauthEmail.trim() || !isValidEmail(oauthEmail)) {
      setOauthEmailError('Enter a valid email address.');
      oauthEmailRef.current?.focus();
      return;
    }
    if (!oauthTicket || !oauthClientNonce) {
      setOauthEmailError('Your provider sign-in session expired. Please start again.');
      return;
    }

    setOauthEmailSubmitting(true);
    try {
      const response = await submitOAuthEmail({
        ticket: oauthTicket,
        client_nonce: oauthClientNonce,
        email: oauthEmail.trim(),
      });
      setOtpLength(response.otp_length ?? 6);
      saveVerification(response.registration_id, response.email || oauthEmail.trim(), 'oauth', response.resend_after, response.expires_in ?? 300, response.otp_length ?? 6);
      setVerifyFlow('oauth');
      setRegistrationId(response.registration_id);
      setPendingEmail(response.email || oauthEmail.trim());
      setVerifyMessage(
        response.message ||
          `We sent a 6-digit verification code to ${response.email || oauthEmail.trim()}.`,
      );
      setResendCountdown(Math.max(1, Number(response.resend_after) || 60));
      setOtpCode('');
      setOtpError(null);
      setResendFeedback(null);
      onChangeMode('verify');
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : 'Unable to send a verification code right now. Please try again.';
      setOauthEmailError(message);
    } finally {
      setOauthEmailSubmitting(false);
    }
  };

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (loginSubmitting) return;
    setLoginServerError(null);

    const effectiveEmail = (loginEmail || loginEmailRef.current?.value || '').trim();
    const effectivePassword = loginPassword || loginPasswordRef.current?.value || '';
    if (!loginEmail && effectiveEmail) setLoginEmail(effectiveEmail);
    if (!loginPassword && effectivePassword) setLoginPassword(effectivePassword);

    const nextErrors: { email?: string; password?: string } = {};
    if (!effectiveEmail) {
      nextErrors.email = 'Enter your registered email address.';
    } else if (!isValidEmail(effectiveEmail)) {
      nextErrors.email = 'Enter a valid email address.';
    }
    if (!effectivePassword) {
      nextErrors.password = 'Enter your password.';
    }

    if (Object.keys(nextErrors).length > 0) {
      setLoginErrors(nextErrors);
      if (nextErrors.email) loginEmailRef.current?.focus();
      else loginPasswordRef.current?.focus();
      return;
    }

    setLoginErrors({});
    if (turnstile.enabled && (!turnstile.configured || !turnstileToken)) {
      setLoginServerError(
        !turnstile.configured
          ? 'Human verification is required but not configured on this server.'
          : 'Please complete the security check to sign in.',
      );
      return;
    }
    setLoginSubmitting(true);
    try {
      const response = await loginAccount({
        email: effectiveEmail,
        password: effectivePassword,
        ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
      });
      if ('verification_required' in response) {
        const pending = readVerification();
        const matchingPending = pending?.email.toLowerCase() === response.email.toLowerCase() ? pending : null;
        const nextId = response.registration_id || matchingPending?.registrationId || '';
        const expiresIn = Number(response.expires_in) || 300;
        const digits = response.otp_length ?? matchingPending?.otpLength ?? 6;
        setOtpLength(digits);
        setVerifyFlow('register');
        setRegistrationId(nextId);
        setPendingEmail(response.email);
        setRecoveryEmail(response.email);
        setVerifyMessage(t(nextId ? 'auth.verifyExistingHelp' : 'auth.verifyRequiredHelp'));
        setResendCountdown(Math.max(0, response.resend_after));
        setOtpExpiryMinutes(Math.max(1, Math.round(expiresIn / 60)));
        setOtpCode('');
        setOtpError(null);
        setResendFeedback(null);
        setLoginPassword('');
        if (response.registration_id) saveVerification(nextId, response.email, 'register', response.resend_after, expiresIn, digits);
        else if (!matchingPending) saveVerification('', '', 'register');
        onChangeMode('verify');
        return;
      }
      await onAuthenticated(response.token, response.user);
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.status === 401 ? t('auth.invalidLogin') : err.detail
          : 'Unable to sign in right now. Please try again.';
      setLoginServerError(message);
      if (turnstile.enabled) bumpTurnstileReset();
    } finally {
      setLoginSubmitting(false);
    }
  };

  const handleForgotSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (forgotSubmitting) return;
    setForgotCode(undefined);
    setForgotError(null);
    setForgotSuccess(null);

    if (!forgotEmail.trim() || !isValidEmail(forgotEmail)) {
      setForgotError('Enter a valid email address.');
      forgotEmailRef.current?.focus();
      return;
    }
    if (turnstile.enabled && (!turnstile.configured || !turnstileToken)) {
      setForgotError(
        !turnstile.configured
          ? 'Human verification is required but not configured on this server.'
          : 'Please complete the security check before continuing.',
      );
      return;
    }

    setForgotSubmitting(true);
    try {
      const response = await forgotPassword({
        email: forgotEmail.trim(),
        ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
      });
      setForgotSuccess(
        response.message ||
          'Check your inbox for the password reset link.',
      );
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : 'Unable to process your request right now. Please try again.';
      setForgotCode(err instanceof AccountApiError ? err.code : undefined);
      setForgotError(err instanceof AccountApiError && err.code === 'account_not_found' && locale === 'vi'
        ? 'Tài khoản không tồn tại. Vui lòng đăng ký.'
        : message);
    } finally {
      if (turnstile.enabled) bumpTurnstileReset();
      setForgotSubmitting(false);
    }
  };

  const handleResetSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setResetError(null);

    if (!resetToken) {
      setResetError('This reset link is missing or expired. Request a new reset email.');
      return;
    }
    if (!resetNewPassword || resetNewPassword.length < 12) {
      setResetError('Use a password with at least 12 characters.');
      resetPasswordRef.current?.focus();
      return;
    }

    setResetSubmitting(true);
    try {
      const response = await resetPassword({
        token: resetToken,
        password: resetNewPassword,
      });
      setResetToken(null);
      setResetNewPassword('');
      onResetCompleted?.();
      setLoginServerError(null);
      setVerifiedBanner(response.message || 'Password updated. Sign in with your new password.');
      onChangeMode('login');
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : 'Unable to reset your password right now. Please request a new link.';
      setResetError(message);
    } finally {
      setResetSubmitting(false);
    }
  };

  const regErrorList = (Object.entries(regErrors) as Array<[RegisterFieldName, string | undefined]>)
    .filter((entry): entry is [RegisterFieldName, string] => Boolean(entry[1]));

  const fieldTargetIds: Record<RegisterFieldName, string> = {
    full_name: `${fieldIdPrefix}-full-name`,
    email: `${fieldIdPrefix}-email`,
    password: `${fieldIdPrefix}-password`,
    confirm_password: `${fieldIdPrefix}-confirm-password`,
  };

  const focusRegisterField = (field: RegisterFieldName) => {
    if (field === 'full_name') fullNameRef.current?.focus();
    else if (field === 'email') emailRef.current?.focus();
    else if (field === 'password') registerPasswordRef.current?.focus();
    else if (field === 'confirm_password') confirmPasswordRef.current?.focus();
  };

  const showLiveMismatch =
    !regErrors.confirm_password &&
    Boolean(confirmPassword) &&
    (confirmTouched || confirmPassword.length >= password.length) &&
    confirmPassword !== password;
  const passwordsMatch = Boolean(password.length >= 12 && confirmPassword && confirmPassword === password);

  return (
    <div className="auth-backdrop" role="presentation" onClick={onClose}>
      <div
        ref={dialogRef}
        className="auth-dialog auth-access-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="auth-dialog-header">
          <div className="auth-brand-row">
            <BrandLogo size={28} />
            <span className="auth-brand-label">Semagist</span>
          </div>

          <button
            type="button"
            className="icon-btn auth-close-btn"
            onClick={onClose}
            aria-label="Close account dialog"
          >
            <X size={18} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>

        {mode === 'register' && (
          <form className="auth-form" onSubmit={handleRegisterSubmit} noValidate>
            <div className="auth-heading-block">
              <h2 id={titleId} className="auth-title">
                {t('auth.createWorkspace')}
              </h2>
              <p className="auth-subtitle">
                {t('auth.registerSub')}
              </p>
            </div>

            {regServerError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <div>
                  <p className="auth-alert-title">Could not complete registration</p>
                  <p className="auth-alert-body">{regServerError}</p>
                </div>
              </div>
            )}

            <OAuthButtons
              providers={providers}
              providersUnavailable={providersUnavailable}
              loadingProvider={oauthLoadingProvider}
              disabled={regSubmitting}
              dividerLabel="or register with email"
              onSelectProvider={(p) => void handleOAuthStart(p)}
            />

            {regErrorList.length > 0 && (
              <div
                ref={errorSummaryRef}
                className="auth-error-summary"
                role="alert"
                tabIndex={-1}
                aria-labelledby={`${fieldIdPrefix}-err-summary-title`}
              >
                <p id={`${fieldIdPrefix}-err-summary-title`} className="auth-error-summary-title">
                  Please review {regErrorList.length}{' '}
                  {regErrorList.length === 1 ? 'field' : 'fields'} below:
                </p>
                <ul>
                  {regErrorList.map(([field, msg]) => (
                    <li key={field}>
                      <a
                        href={`#${fieldTargetIds[field]}`}
                        onClick={(ev) => {
                          ev.preventDefault();
                          focusRegisterField(field);
                        }}
                      >
                        {msg}
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="auth-field">
              <label htmlFor={fieldTargetIds.full_name} className="auth-label">
                Full name <span className="auth-req" aria-hidden="true">*</span>
              </label>
              <input
                ref={fullNameRef}
                id={fieldTargetIds.full_name}
                name="full_name"
                type="text"
                autoComplete="name"
                required
                value={fullName}
                onChange={(e) => {
                  setFullName(e.target.value);
                  if (regErrors.full_name) {
                    setRegErrors((prev) => ({ ...prev, full_name: undefined }));
                  }
                }}
                aria-invalid={Boolean(regErrors.full_name)}
                aria-describedby={regErrors.full_name ? `${fieldTargetIds.full_name}-err` : undefined}
                placeholder="Dr. Ada Lovelace"
                className={`auth-input ${regErrors.full_name ? 'has-error' : ''}`}
              />
              {regErrors.full_name && (
                <p id={`${fieldTargetIds.full_name}-err`} className="auth-field-error">
                  {regErrors.full_name}
                </p>
              )}
            </div>

            <div className="auth-field">
              <label htmlFor={fieldTargetIds.email} className="auth-label">
                Email address <span className="auth-req" aria-hidden="true">*</span>
              </label>
              <input
                ref={emailRef}
                id={fieldTargetIds.email}
                name="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (regErrors.email) {
                    setRegErrors((prev) => ({ ...prev, email: undefined }));
                  }
                }}
                aria-invalid={Boolean(regErrors.email)}
                aria-describedby={regErrors.email ? `${fieldTargetIds.email}-err` : undefined}
                placeholder="email@example.com"
                className={`auth-input ${regErrors.email ? 'has-error' : ''}`}
              />
              {regErrors.email && (
                <p id={`${fieldTargetIds.email}-err`} className="auth-field-error">
                  {regErrors.email}
                </p>
              )}
            </div>

            <div className="auth-field">
              <label htmlFor={fieldTargetIds.password} className="auth-label">
                Password <span className="auth-req" aria-hidden="true">*</span>
              </label>
              <PasswordInput
                inputRef={registerPasswordRef}
                id={fieldTargetIds.password}
                name="password"
                value={password}
                onChange={(val) => {
                  setPassword(val);
                  if (regErrors.password) {
                    setRegErrors((prev) => ({ ...prev, password: undefined }));
                  }
                  if (regErrors.confirm_password && val === confirmPassword) {
                    setRegErrors((prev) => ({ ...prev, confirm_password: undefined }));
                  }
                }}
                autoComplete="new-password"
                minLength={12}
                required
                hasError={Boolean(regErrors.password)}
                describedBy={
                  regErrors.password
                    ? `${fieldTargetIds.password}-err`
                    : `${fieldTargetIds.password}-hint`
                }
                placeholder={t('auth.passwordPlaceholder')}
              />
              {regErrors.password ? (
                <p id={`${fieldTargetIds.password}-err`} className="auth-field-error">
                  {regErrors.password}
                </p>
              ) : (
                <p id={`${fieldTargetIds.password}-hint`} className="auth-field-hint">
                  {t('auth.passwordMinHint')}
                </p>
              )}
            </div>

            <div className="auth-field">
              <label htmlFor={fieldTargetIds.confirm_password} className="auth-label">
                {t('auth.confirmPasswordLabel')} <span className="auth-req" aria-hidden="true">*</span>
              </label>
              <PasswordInput
                inputRef={confirmPasswordRef}
                id={fieldTargetIds.confirm_password}
                name="confirm_password"
                value={confirmPassword}
                onChange={(val) => {
                  setConfirmPassword(val);
                  if (regErrors.confirm_password) {
                    setRegErrors((prev) => ({ ...prev, confirm_password: undefined }));
                  }
                }}
                onBlur={() => {
                  if (confirmPassword) setConfirmTouched(true);
                }}
                autoComplete="new-password"
                minLength={12}
                required
                hasError={Boolean(regErrors.confirm_password || showLiveMismatch)}
                describedBy={
                  regErrors.confirm_password || showLiveMismatch
                    ? `${fieldTargetIds.confirm_password}-err`
                    : passwordsMatch
                      ? `${fieldTargetIds.confirm_password}-match`
                      : undefined
                }
                placeholder={t('auth.confirmPasswordPlaceholder')}
              />
              {regErrors.confirm_password ? (
                <p id={`${fieldTargetIds.confirm_password}-err`} className="auth-field-error" role="alert">
                  {regErrors.confirm_password}
                </p>
              ) : showLiveMismatch ? (
                <p id={`${fieldTargetIds.confirm_password}-err`} className="auth-field-error" role="alert">
                  {t('auth.passwordMismatch')}
                </p>
              ) : passwordsMatch ? (
                <p id={`${fieldTargetIds.confirm_password}-match`} className="auth-field-success" role="status">
                  <CheckCircle2 size={13} strokeWidth={2} aria-hidden="true" />
                  <span>{t('auth.passwordMatch')}</span>
                </p>
              ) : null}
            </div>

            <TurnstileWidget
              config={turnstile}
              action="register"
              resetKey={turnstileResetKey}
              onTokenChange={setTurnstileToken}
            />

            <button
              type="submit"
              className="btn btn-primary btn-block auth-submit-btn"
              disabled={regSubmitting || oauthLoadingProvider !== null || (turnstile.enabled && !turnstile.configured)}
            >
              {regSubmitting ? (
                <>
                  <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
                  <span>{t('auth.sendingCode')}</span>
                </>
              ) : (
                <span>{t('auth.createAccountBtn')}</span>
              )}
            </button>

            <p className="auth-switch-note">
              {t('auth.alreadyAccount')}{' '}
              <button
                type="button"
                className="auth-inline-link"
                onClick={() => onChangeMode('login')}
              >
                {t('auth.signInInstead')}
              </button>
            </p>
          </form>
        )}

        {mode === 'verify' && (
          <form className="auth-form" onSubmit={handleVerifySubmit} noValidate>
            <div className="auth-heading-block">
              <h2 id={titleId} className="auth-title">
                {t(registrationId ? 'auth.verifyTitle' : 'auth.requestCodeTitle')}
              </h2>
              <p className="auth-subtitle">{registrationId
                ? verifyMessage || 'Enter the 6-digit verification code sent to your inbox.'
                : verifyMessage || t('auth.codeRecoveryHelp')}</p>
              {pendingEmail && registrationId && (
                <p className="auth-pending-email">
                  <strong>{t('auth.codeSentTo', { email: pendingEmail })}</strong> · {t('auth.codeExpiresIn', { minutes: otpExpiryMinutes })}
                </p>
              )}
            </div>

            {!registrationId && (
              <div className="auth-field" style={{ marginBottom: '0.85rem' }}>
                <label htmlFor={`${fieldIdPrefix}-recovery-email`} className="auth-label">
                  Account email address
                </label>
                <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                  <input
                    id={`${fieldIdPrefix}-recovery-email`}
                    type="email"
                    autoComplete="email"
                    value={recoveryEmail}
                    onChange={(e) => {
                      setRecoveryEmail(e.target.value);
                      if (otpError) setOtpError(null);
                    }}
                    placeholder="email@example.com"
                    className="auth-input"
                    style={{ flex: '1 1 200px' }}
                  />
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    disabled={recoverySubmitting || resendCountdown > 0}
                    onClick={() => void handleResendByEmail()}
                  >
                    {recoverySubmitting ? t('auth.sendingCode') : resendCountdown > 0 ? t('auth.sendCodeIn', { seconds: resendCountdown }) : t('auth.sendCode')}
                  </button>
                </div>
              </div>
            )}

            {otpError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <div>
                  <p className="auth-alert-title">{t('auth.verificationFailed')}</p>
                  <p className="auth-alert-body">{otpError}</p>
                </div>
              </div>
            )}

            {resendFeedback && (
              <div className="auth-alert is-success" role="status">
                <CheckCircle2 size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{resendFeedback}</p>
              </div>
            )}

            {registrationId && <><div className="auth-field">
              <label htmlFor={`${fieldIdPrefix}-otp`} className="auth-label">
                {t('auth.verifyCodeLabel', { digits: otpLength })}
              </label>
              <input
                ref={otpInputRef}
                id={`${fieldIdPrefix}-otp`}
                name="one-time-code"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={otpLength}
                value={otpCode}
                onChange={(e) => {
                  const digits = e.target.value.replace(/\D/g, '').slice(0, otpLength);
                  setOtpCode(digits);
                  if (otpError) setOtpError(null);
                }}
                placeholder={'0'.repeat(otpLength)}
                className={`auth-input auth-otp-input ${otpError ? 'has-error' : ''}`}
              />
              <p className="auth-field-hint">
                {verifyFlow === 'oauth'
                  ? 'After verifying, you will enter your Semagist workspace immediately.'
                  : 'Check your inbox and spam folder. Already verified? Sign in below.'}
              </p>
            </div>

            <button
              type="submit"
              className="btn btn-primary btn-block auth-submit-btn"
              disabled={verifySubmitting}
            >
              {verifySubmitting ? (
                <>
                  <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
                  <span>{t('auth.verifyingCode')}</span>
                </>
              ) : (
                <>
                  <ShieldCheck size={16} strokeWidth={1.85} aria-hidden="true" />
                  <span>{t('auth.verifyEmail')}</span>
                </>
              )}
            </button></>}

            <TurnstileWidget
              config={turnstile}
              action="resend_otp"
              resetKey={turnstileResetKey}
              compact
              onTokenChange={setTurnstileToken}
            />

            <div className="auth-verify-footer">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={!registrationId || resendCountdown > 0 || resendSubmitting}
                onClick={() => void handleResendCode()}
              >
                <RefreshCw size={14} strokeWidth={1.8} aria-hidden="true" />
                <span>
                  {resendSubmitting
                    ? t('auth.sendingCode')
                    : resendCountdown > 0
                      ? t('auth.resendIn', { seconds: resendCountdown })
                      : t('auth.resendCode')}
                </span>
              </button>

              <button
                type="button"
                className="auth-inline-link"
                onClick={() => onChangeMode(verifyFlow === 'oauth' ? 'login' : 'register')}
              >
                <ArrowLeft size={13} strokeWidth={1.8} aria-hidden="true" />
                <span>{!registrationId ? 'Start registration' : verifyFlow === 'oauth' ? 'Back to sign in' : 'Edit details'}</span>
              </button>
            </div>
            <p className="auth-switch-note">
              Already verified?{' '}
              <button
                type="button"
                className="auth-inline-link"
                onClick={() => onChangeMode('login')}
              >
                Sign in
              </button>
            </p>
          </form>
        )}

        {mode === 'oauth-email' && (
          <form className="auth-form" onSubmit={handleOAuthEmailSubmit} noValidate>
            <div className="auth-heading-block">
              <div className="auth-verify-badge">
                <MailCheck size={15} strokeWidth={1.85} aria-hidden="true" />
                <span>Finish sign-in</span>
              </div>
              <h2 id={titleId} className="auth-title">
                Confirm your email address
              </h2>
              <p className="auth-subtitle">
                {initialOAuthEmail?.message ||
                  'Your provider did not share a verified email address. Enter an email below to receive a 6-digit verification code.'}
              </p>
            </div>

            {oauthEmailError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{oauthEmailError}</p>
              </div>
            )}

            <div className="auth-field">
              <label htmlFor={`${fieldIdPrefix}-oauth-email`} className="auth-label">
                Email address <span className="auth-req" aria-hidden="true">*</span>
              </label>
              <input
                ref={oauthEmailRef}
                id={`${fieldIdPrefix}-oauth-email`}
                name="email"
                type="email"
                autoComplete="email"
                required
                value={oauthEmail}
                onChange={(e) => {
                  setOauthEmail(e.target.value);
                  if (oauthEmailError) setOauthEmailError(null);
                }}
                aria-invalid={Boolean(oauthEmailError)}
                placeholder="email@example.com"
                className={`auth-input ${oauthEmailError ? 'has-error' : ''}`}
              />
            </div>

            <button
              type="submit"
              className="btn btn-primary btn-block auth-submit-btn"
              disabled={oauthEmailSubmitting}
            >
              {oauthEmailSubmitting ? (
                <>
                  <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
                  <span>Sending code…</span>
                </>
              ) : (
                <span>Send verification code</span>
              )}
            </button>

            <div className="auth-verify-footer">
              <button
                type="button"
                className="auth-inline-link"
                onClick={() => onChangeMode('login')}
              >
                <ArrowLeft size={13} strokeWidth={1.8} aria-hidden="true" />
                <span>Back to sign in</span>
              </button>
            </div>
          </form>
        )}

        {mode === 'login' && (
          <form className="auth-form" onSubmit={handleLoginSubmit} noValidate>
            <div className="auth-heading-block">
              <h2 id={titleId} className="auth-title">
                {t('auth.signInTitle')}
              </h2>
              <p className="auth-subtitle">
                {t('auth.signInSub')}
              </p>
            </div>

            {verifiedBanner && (
              <div className="auth-alert is-success" role="status">
                <CheckCircle2 size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{verifiedBanner}</p>
              </div>
            )}

            {loginServerError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <div>
                  <p className="auth-alert-title">{t('auth.signInFailed')}</p>
                  <p className="auth-alert-body">{loginServerError}</p>
                </div>
              </div>
            )}

            <OAuthButtons
              providers={providers}
              providersUnavailable={providersUnavailable}
              loadingProvider={oauthLoadingProvider}
              disabled={loginSubmitting}
              dividerLabel="or continue with email"
              onSelectProvider={(p) => void handleOAuthStart(p)}
            />

            <div className="auth-field">
              <label htmlFor={`${fieldIdPrefix}-login-email`} className="auth-label">
                {t('auth.emailLabel')}
              </label>
              <input
                ref={loginEmailRef}
                id={`${fieldIdPrefix}-login-email`}
                name="email"
                type="email"
                autoComplete="email"
                required
                value={loginEmail}
                onChange={(e) => {
                  setLoginEmail(e.target.value);
                  if (loginErrors.email) setLoginErrors((prev) => ({ ...prev, email: undefined }));
                }}
                aria-invalid={Boolean(loginErrors.email)}
                aria-describedby={loginErrors.email ? `${fieldIdPrefix}-login-email-err` : undefined}
                placeholder="email@example.com"
                className={`auth-input ${loginErrors.email ? 'has-error' : ''}`}
              />
              {loginErrors.email && (
                <p id={`${fieldIdPrefix}-login-email-err`} className="auth-field-error">
                  {loginErrors.email}
                </p>
              )}
            </div>

            <div className="auth-field">
              <div className="auth-label-row">
                <label htmlFor={`${fieldIdPrefix}-login-password`} className="auth-label">
                  {t('auth.passwordLabel')}
                </label>
                <button
                  type="button"
                  className="auth-inline-link auth-label-link"
                  onClick={() => {
                    setForgotEmail(loginEmail);
                    setForgotError(null);
                    setForgotSuccess(null);
                    onChangeMode('forgot');
                  }}
                >
                  {t('auth.forgotPassword')}
                </button>
              </div>
              <PasswordInput
                inputRef={loginPasswordRef}
                id={`${fieldIdPrefix}-login-password`}
                name="password"
                value={loginPassword}
                onChange={(val) => {
                  setLoginPassword(val);
                  if (loginErrors.password) {
                    setLoginErrors((prev) => ({ ...prev, password: undefined }));
                  }
                }}
                autoComplete="current-password"
                required
                hasError={Boolean(loginErrors.password)}
                describedBy={
                  loginErrors.password ? `${fieldIdPrefix}-login-password-err` : undefined
                }
                placeholder={t('auth.passwordLabel')}
              />
              {loginErrors.password && (
                <p id={`${fieldIdPrefix}-login-password-err`} className="auth-field-error">
                  {loginErrors.password}
                </p>
              )}
            </div>

            <TurnstileWidget
              config={turnstile}
              action="login"
              resetKey={turnstileResetKey}
              onTokenChange={setTurnstileToken}
            />

            <button
              type="submit"
              className="btn btn-primary btn-block auth-submit-btn"
              disabled={loginSubmitting || oauthLoadingProvider !== null || (turnstile.enabled && !turnstile.configured)}
            >
              {loginSubmitting ? (
                <>
                  <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
                  <span>{t('auth.signingIn')}</span>
                </>
              ) : (
                <>
                  <KeyRound size={15} strokeWidth={1.85} aria-hidden="true" />
                  <span>{t('nav.signIn')}</span>
                </>
              )}
            </button>

            <p className="auth-switch-note">
              {t('auth.needAccount')}{' '}
              <button
                type="button"
                className="auth-inline-link"
                onClick={() => onChangeMode('register')}
              >
                {t('auth.createAccountBtn')}
              </button>
            </p>
          </form>
        )}

        {mode === 'forgot' && (
          <form className="auth-form" onSubmit={handleForgotSubmit} noValidate>
            <div className="auth-heading-block">
              <h2 id={titleId} className="auth-title">
                Reset your password
              </h2>
              <p className="auth-subtitle">
                Enter your email address and we will send password reset instructions if an account
                exists.
              </p>
            </div>

            {forgotError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{forgotError}</p>
                {forgotCode === 'account_not_found' && (
                  <button type="button" className="auth-inline-link" onClick={() => {
                    setEmail(forgotEmail.trim());
                    onChangeMode('register');
                  }}>Create account</button>
                )}
                {forgotCode === 'verification_required' && (
                  <button type="button" className="auth-inline-link" onClick={() => {
                    setVerifyFlow('register');
                    setRegistrationId('');
                    setOtpCode('');
                    setOtpError(null);
                    setPendingEmail(forgotEmail.trim());
                    setRecoveryEmail(forgotEmail.trim());
                    onChangeMode('verify');
                  }}>Verify email</button>
                )}
              </div>
            )}

            {forgotSuccess && (
              <div className="auth-alert is-success" role="status">
                <CheckCircle2 size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{forgotSuccess}</p>
              </div>
            )}

            <div className="auth-field">
              <label htmlFor={`${fieldIdPrefix}-forgot-email`} className="auth-label">
                Email address
              </label>
              <input
                ref={forgotEmailRef}
                id={`${fieldIdPrefix}-forgot-email`}
                name="email"
                type="email"
                autoComplete="email"
                required
                disabled={forgotSubmitting}
                value={forgotEmail}
                onChange={(e) => {
                  setForgotEmail(e.target.value);
                  if (forgotError) setForgotError(null);
                }}
                aria-invalid={Boolean(forgotError)}
                placeholder="email@example.com"
                className={`auth-input ${forgotError ? 'has-error' : ''}`}
              />
            </div>

            <TurnstileWidget
              config={turnstile}
              action="forgot_password"
              resetKey={turnstileResetKey}
              onTokenChange={setTurnstileToken}
            />

            <button
              type="submit"
              className="btn btn-primary btn-block auth-submit-btn"
              disabled={forgotSubmitting || (turnstile.enabled && !turnstile.configured)}
            >
              {forgotSubmitting ? (
                <>
                  <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
                  <span>Sending instructions…</span>
                </>
              ) : (
                <span>Send reset instructions</span>
              )}
            </button>

            <div className="auth-verify-footer">
              <button
                type="button"
                className="auth-inline-link"
                onClick={() => onChangeMode('login')}
              >
                <ArrowLeft size={13} strokeWidth={1.8} aria-hidden="true" />
                <span>Back to sign in</span>
              </button>
            </div>
          </form>
        )}

        {mode === 'reset' && (
          <form className="auth-form" onSubmit={handleResetSubmit} noValidate>
            <div className="auth-heading-block">
              <h2 id={titleId} className="auth-title">
                Choose a new password
              </h2>
              <p className="auth-subtitle">
                Create a new password of at least 12 characters for your Semagist account.
              </p>
            </div>

            {!resetToken && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <div>
                  <p className="auth-alert-title">Reset link unavailable</p>
                  <p className="auth-alert-body">
                    This reset link is missing or has expired.{' '}
                    <button
                      type="button"
                      className="auth-inline-link"
                      onClick={() => onChangeMode('forgot')}
                    >
                      Request a new link
                    </button>
                    .
                  </p>
                </div>
              </div>
            )}

            {resetError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{resetError}</p>
              </div>
            )}

            <div className="auth-field">
              <label htmlFor={`${fieldIdPrefix}-reset-password`} className="auth-label">
                New password <span className="auth-req" aria-hidden="true">*</span>
              </label>
              <PasswordInput
                inputRef={resetPasswordRef}
                id={`${fieldIdPrefix}-reset-password`}
                name="password"
                value={resetNewPassword}
                onChange={(val) => {
                  setResetNewPassword(val);
                  if (resetError) setResetError(null);
                }}
                autoComplete="new-password"
                minLength={12}
                required
                hasError={Boolean(resetError)}
                describedBy={`${fieldIdPrefix}-reset-hint`}
                placeholder="At least 12 characters"
              />
              <p id={`${fieldIdPrefix}-reset-hint`} className="auth-field-hint">
                Minimum 12 characters. Password managers and paste are supported.
              </p>
            </div>

            <button
              type="submit"
              className="btn btn-primary btn-block auth-submit-btn"
              disabled={resetSubmitting || !resetToken}
            >
              {resetSubmitting ? (
                <>
                  <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
                  <span>Updating password…</span>
                </>
              ) : (
                <span>Update password</span>
              )}
            </button>

            <div className="auth-verify-footer">
              <button
                type="button"
                className="auth-inline-link"
                onClick={() => onChangeMode('login')}
              >
                <ArrowLeft size={13} strokeWidth={1.8} aria-hidden="true" />
                <span>Back to sign in</span>
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
};

/* -------------------------------------------------------------------------- */
/* Account Profile, Onboarding & Security Modal                               */
/* -------------------------------------------------------------------------- */

interface AccountModalProps {
  user: AuthUser;
  token: string;
  onClose: () => void;
  onUpdated: (user: AuthUser, nextToken?: string) => Promise<void>;
  onLogout: () => Promise<void>;
  providers?: OAuthProvidersResponse;
  initialNotice?: AccountModalNotice | null;
}

/** Settings uses the application's theme action so all workspace surfaces stay in sync. */
const AccountPreferences: React.FC = () => {
  const { t } = useI18n();
  const [appearance, setAppearance] = useState<ThemeMode>(() =>
    document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');
  useEffect(() => {
    const observer = new MutationObserver(() =>
      setAppearance(document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => observer.disconnect();
  }, []);
  return <div className="auth-form acct-preferences">
    <div className="auth-heading-block">
      <h2 className="auth-title">{t('settings.preferences')}</h2>
      <p className="auth-subtitle">{t('settings.preferencesNavSub')}</p>
    </div>
    <section className="acct-preference-section" aria-labelledby="acct-appearance-title">
      <h3 id="acct-appearance-title">{t('settings.appearance')}</h3>
      <p>{t('settings.appearanceSub')}</p>
      <div className="acct-theme-options" role="group" aria-label={t('settings.appearance')}>
        {(['light', 'dark'] as const).map(mode => <button key={mode} type="button"
          className={`acct-theme-option ${appearance === mode ? 'is-selected' : ''}`}
          aria-pressed={appearance === mode}
          onClick={() => window.dispatchEvent(new CustomEvent('semagist:select-theme', { detail: mode }))}>
          <span className={`acct-theme-preview is-${mode}`} aria-hidden="true"><i /><i /><i /></span>
          <span>{mode === 'light' ? <Sun size={16} aria-hidden="true" /> : <Moon size={16} aria-hidden="true" />}
            {t(mode === 'light' ? 'settings.light' : 'settings.dark')}
            {appearance === mode && <Check size={16} className="acct-theme-check" aria-hidden="true" />}
          </span>
        </button>)}
      </div>
    </section>
    <section className="acct-preference-section" aria-labelledby="acct-language-title">
      <h3 id="acct-language-title">{t('settings.language')}</h3>
      <p>{t('settings.languageSub')}</p>
      <LanguageSelector />
    </section>
    <p className="acct-save-hint"><CheckCircle2 size={15} aria-hidden="true" />{t('settings.instantSave')}</p>
  </div>;
};

export const AccountModal: React.FC<AccountModalProps> = ({
  user,
  token,
  onClose,
  onUpdated,
  onLogout,
  providers = DEFAULT_PROVIDERS,
  initialNotice = null,
}) => {
  const { t, locale } = useI18n();
  const isOnboarding = Boolean(user.onboarding_required);
  const titleId = useId();
  const fieldIdPrefix = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const fullNameRef = useRef<HTMLInputElement>(null);
  const reauthPasswordRef = useRef<HTMLInputElement>(null);

  useModalDialogBehavior(true, onClose, dialogRef, !isOnboarding);

  const [tab, setTab] = useState<'profile' | 'security' | 'preferences'>(
    !isOnboarding && initialNotice?.tab === 'security' ? 'security' : 'profile',
  );

  // Profile fields
  const [fullName, setFullName] = useState(user.full_name);
  const [researchInterests, setResearchInterests] = useState(user.research_interests);
  const [personalInfo, setPersonalInfo] = useState(user.personal_info);

  // Sequential Onboarding state
  const [onboardingStep, setOnboardingStep] = useState<1 | 2 | 3>(1);
  const [age, setAge] = useState('');
  const [roleChoice, setRoleChoice] = useState('');
  const [roleOtherText, setRoleOtherText] = useState('');
  const [affiliation, setAffiliation] = useState('');
  const [otherInterestOpen, setOtherInterestOpen] = useState(false);
  const [otherInterestText, setOtherInterestText] = useState('');

  const stepHeadingRef = useRef<HTMLHeadingElement>(null);
  const [fieldErrors, setFieldErrors] = useState<{
    name?: string;
    age?: string;
    role?: string;
    roleOther?: string;
    interests?: string;
  }>({});

  const [saving, setSaving] = useState(false);
  const [profileError, setProfileError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  // Monthly-limited explicit rename UI state
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameDraft, setRenameDraft] = useState(user.full_name);
  const [renaming, setRenaming] = useState(false);

  // Security & linking state
  const [securityError, setSecurityError] = useState<string | null>(initialNotice?.error ?? null);
  const [securityNotice, setSecurityNotice] = useState<string | null>(initialNotice?.notice ?? null);

  const [pendingLinkProvider, setPendingLinkProvider] = useState<OAuthProvider | null>(null);
  const [reauthPassword, setReauthPassword] = useState('');
  const [linkingProvider, setLinkingProvider] = useState<OAuthProvider | null>(null);

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [passwordSubmitting, setPasswordSubmitting] = useState(false);

  useEffect(() => {
    setFullName(user.full_name);
    setRenameDraft(user.full_name);
    setResearchInterests(user.research_interests);
    setPersonalInfo(user.personal_info);
  }, [user]);

  useEffect(() => {
    if (!isOnboarding && initialNotice?.tab) {
      setTab(initialNotice.tab);
    }
    if (initialNotice?.error) setSecurityError(initialNotice.error);
    if (initialNotice?.notice) setSecurityNotice(initialNotice.notice);
  }, [initialNotice, isOnboarding]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (tab === 'profile' || isOnboarding) fullNameRef.current?.focus();
    }, 30);
    return () => window.clearTimeout(timer);
  }, [tab, isOnboarding]);

  useEffect(() => {
    if (isOnboarding && onboardingStep > 1) stepHeadingRef.current?.focus();
  }, [isOnboarding, onboardingStep]);

  useEffect(() => {
    if (pendingLinkProvider) {
      const timer = window.setTimeout(() => reauthPasswordRef.current?.focus(), 20);
      return () => window.clearTimeout(timer);
    }
  }, [pendingLinkProvider]);

  const selectedTopics = useMemo(
    () =>
      new Set(
        researchInterests
          .split(',')
          .map((s) => s.trim().toLowerCase())
          .filter(Boolean),
      ),
    [researchInterests],
  );

  const toggleSuggestedInterest = (topic: string) => {
    const current = researchInterests
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const exists = current.some((item) => item.toLowerCase() === topic.toLowerCase());
    const next = exists
      ? current.filter((item) => item.toLowerCase() !== topic.toLowerCase())
      : [...current, topic];
    setResearchInterests(next.join(', '));
    setSavedNotice(null);
    setFieldErrors((p) => ({ ...p, interests: undefined }));
  };

  const handleOnboardingNext = () => {
    setProfileError(null);
    if (onboardingStep === 1) {
      const errors: typeof fieldErrors = {};
      if (fullName.trim().length < 2) errors.name = 'Enter your name (at least 2 characters).';
      const parsedAge = Number.parseInt(age.trim(), 10);
      if (!Number.isFinite(parsedAge) || parsedAge < 10 || parsedAge > 110) {
        errors.age = 'Enter an age between 10 and 110.';
      }
      setFieldErrors(errors);
      if (errors.name) {
        document.getElementById(`${fieldIdPrefix}-onb-name`)?.focus();
        return;
      }
      if (errors.age) {
        document.getElementById(`${fieldIdPrefix}-onb-age`)?.focus();
        return;
      }
      setOnboardingStep(2);
      return;
    }
    if (onboardingStep === 2) {
      const errors: typeof fieldErrors = {};
      if (!roleChoice) errors.role = 'Choose the option that fits you best.';
      else if (roleChoice === 'other' && !roleOtherText.trim()) errors.roleOther = 'Tell us your role.';
      setFieldErrors(errors);
      if (errors.roleOther) {
        document.getElementById(`${fieldIdPrefix}-onb-role-other`)?.focus();
        return;
      }
      if (errors.role) return;
      setOnboardingStep(3);
    }
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setProfileError(null);
    setSavedNotice(null);

    if (isOnboarding && onboardingStep < 3) {
      handleOnboardingNext();
      return;
    }

    const nameToSave = isOnboarding ? fullName.trim() : user.full_name.trim();
    if (!nameToSave) {
      setProfileError(t('settings.nameRequired'));
      return;
    }
    if (nameToSave.length < 2) {
      setProfileError(t('settings.nameTooShort'));
      return;
    }

    const baseTopics = researchInterests
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const customTopics = otherInterestOpen
      ? otherInterestText
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean)
      : [];
    const combinedInterests = Array.from(new Set([...baseTopics, ...customTopics])).join(', ');

    if (!combinedInterests || combinedInterests.length < 2) {
      if (isOnboarding) setFieldErrors({ interests: 'Pick at least one topic, or add your own under Others.' });
      else setProfileError(t('settings.interestsRequired'));
      return;
    }
    setFieldErrors({});

    let compiledPersonalInfo = personalInfo.trim();
    if (isOnboarding) {
      const selectedRole = ONBOARDING_ROLES.find((r) => r.id === roleChoice);
      const roleLabel = roleChoice === 'other' ? roleOtherText.trim() : (selectedRole?.label ?? roleChoice);
      const infoParts = [`Age: ${age.trim()}`, `Role: ${roleLabel}`];
      if (affiliation.trim()) infoParts.push(`Affiliation: ${affiliation.trim()}`);
      compiledPersonalInfo = infoParts.join(' · ');
    }

    setSaving(true);
    try {
      const updated = await updateCurrentUser(token, {
        full_name: nameToSave,
        phone: '',
        personal_info: compiledPersonalInfo,
        research_interests: combinedInterests,
      });
      await onUpdated(updated);
      if (!updated.onboarding_required) {
        setSavedNotice(t('settings.profileSaved'));
      }
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : t('settings.profileSaveError');
      setProfileError(message);
    } finally {
      setSaving(false);
    }
  };

  const profileDirty =
    researchInterests.trim() !== user.research_interests.trim() ||
    personalInfo.trim() !== user.personal_info.trim();

  const nextRenameUnlockAt =
    typeof user.next_name_change_at === 'number' && user.next_name_change_at * 1000 > Date.now()
      ? user.next_name_change_at
      : null;

  const handleRenameSubmit = async () => {
    const trimmed = renameDraft.trim();
    setProfileError(null);
    setSavedNotice(null);
    if (!trimmed || trimmed.length < 2) {
      setProfileError(t('settings.nameTooShort'));
      return;
    }
    if (trimmed === user.full_name.trim()) {
      setRenameOpen(false);
      return;
    }
    setRenaming(true);
    try {
      const updated = await renameCurrentUser(token, trimmed);
      await onUpdated(updated);
      setRenameOpen(false);
      setSavedNotice(t('auth.renameSuccess'));
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : t('settings.renameError');
      setProfileError(message);
    } finally {
      setRenaming(false);
    }
  };

  const handleConnectProvider = async (provider: OAuthProvider) => {
    setSecurityError(null);
    setSecurityNotice(null);

    if (user.has_password) {
      setPendingLinkProvider(provider);
      setReauthPassword('');
      return;
    }

    setLinkingProvider(provider);
    try {
      await launchOAuthFlow(provider, 'link', token);
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : t('settings.linkError', { provider: providerLabel(provider) });
      setSecurityError(message);
      setLinkingProvider(null);
    }
  };

  const handleReauthAndLink = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pendingLinkProvider) return;
    setSecurityError(null);

    if (!reauthPassword) {
      setSecurityError(t('settings.passwordRequired'));
      reauthPasswordRef.current?.focus();
      return;
    }

    const provider = pendingLinkProvider;
    setLinkingProvider(provider);
    try {
      const check = await reauthenticateAccount(token, { password: reauthPassword });
      if (!check.ok) {
        setSecurityError(t('settings.passwordVerifyError'));
        setLinkingProvider(null);
        return;
      }
      await launchOAuthFlow(provider, 'link', token);
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : t('settings.passwordVerifyError');
      setSecurityError(message);
      setLinkingProvider(null);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setSecurityError(null);
    setSecurityNotice(null);

    if (user.has_password && !currentPassword) {
      setSecurityError(t('settings.passwordRequired'));
      return;
    }
    if (!newPassword || newPassword.length < 12) {
      setSecurityError(t('settings.passwordTooShort'));
      return;
    }

    setPasswordSubmitting(true);
    try {
      const result = await changePassword(token, {
        current_password: user.has_password ? currentPassword : '',
        password: newPassword,
      });
      await onUpdated(result.user, result.token);
      setCurrentPassword('');
      setNewPassword('');
      setSecurityNotice(
        user.has_password
          ? t('settings.passwordUpdated')
          : t('settings.passwordAdded'),
      );
    } catch (err) {
      const message =
        err instanceof AccountApiError
          ? err.detail
          : t('settings.passwordSaveError');
      setSecurityError(message);
    } finally {
      setPasswordSubmitting(false);
    }
  };

  const visibleProviders = (['google', 'github'] as const).filter(
    (p) => providers[p] || user.providers.includes(p),
  );

  return (
    <div
      className="auth-backdrop"
      role="presentation"
      onClick={isOnboarding ? undefined : onClose}
    >
      <div
        ref={dialogRef}
        className={`auth-dialog ${!isOnboarding ? 'acct-settings-dialog' : ''}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="auth-dialog-header auth-account-header">
          {isOnboarding ? <div className="auth-brand-row">
            <BrandLogo size={18} /><span className="auth-brand-label">Set up your workspace</span>
          </div> : <div className="acct-settings-heading">
            <h2 id={titleId}>{t('settings.title')}</h2>
            <p>{t('settings.subtitle')}</p>
          </div>}

          {!isOnboarding && (
            <button
              type="button"
              className="icon-btn auth-close-btn"
              onClick={onClose}
              aria-label={t('auth.closeDialogAria')}
            >
              <X size={18} strokeWidth={1.75} aria-hidden="true" />
            </button>
          )}
        </div>

        {!isOnboarding && (
          <MotionConfig reducedMotion="user">
          <nav className="acct-settings-nav" role="tablist" aria-label={t('settings.title')}>
            {([
              ['profile', UserRound, 'settings.profile', 'settings.profileNavSub'],
              ['security', ShieldCheck, 'settings.security', 'settings.securityNavSub'],
              ['preferences', SlidersHorizontal, 'settings.preferences', 'settings.preferencesNavSub'],
            ] as const).map(([key, Icon, label, sub], index, items) => <button
              key={key} id={`${fieldIdPrefix}-tab-${key}`} type="button" role="tab"
              aria-selected={tab === key} aria-controls={`${fieldIdPrefix}-panel-${key}`}
              tabIndex={tab === key ? 0 : -1}
              className={`acct-settings-tab ${tab === key ? 'is-active' : ''}`}
              onClick={() => { setProfileError(null); setSecurityError(null); setTab(key); }}
              onKeyDown={event => {
                if (!['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
                event.preventDefault();
                const nextIndex = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 :
                  (index + (event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length;
                const next = items[nextIndex][0];
                setTab(next);
                document.getElementById(`${fieldIdPrefix}-tab-${next}`)?.focus();
              }}>
              {tab === key && (
                <motion.span
                  layoutId={`${fieldIdPrefix}-pill`}
                  className="acct-settings-tab-pill"
                  transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                  aria-hidden="true"
                />
              )}
              <Icon size={18} aria-hidden="true" />
              <span><strong>{t(label)}</strong><small>{t(sub)}</small></span>
            </button>)}
            <div className="acct-nav-identity">
              <span className="acct-avatar" aria-hidden="true">{accountInitials(user.full_name, user.email)}</span>
              <span><strong>{user.full_name}</strong><small>{user.email}</small></span>
            </div>
          </nav>
          </MotionConfig>
        )}

        <div className={!isOnboarding ? 'acct-settings-content' : undefined}
          role={!isOnboarding ? 'tabpanel' : undefined}
          id={!isOnboarding ? `${fieldIdPrefix}-panel-${tab}` : undefined}
          aria-labelledby={!isOnboarding ? `${fieldIdPrefix}-tab-${tab}` : undefined}
          tabIndex={!isOnboarding ? 0 : undefined}>

        {isOnboarding ? (
          <form className="auth-form" onSubmit={handleSaveProfile} noValidate>
            <div className="onb-progress-wrap" role="group" aria-label={`Setup step ${onboardingStep} of 3`}>
              <ol className="onb-steps-row" aria-hidden="true">
                {ONBOARDING_STEP_LABELS.map((label, i) => (
                  <li key={label} className={`onb-step-dot${i + 1 < onboardingStep ? ' is-done' : i + 1 === onboardingStep ? ' is-active' : ''}`}>
                    <span className="onb-step-node">{i + 1 < onboardingStep ? <Check size={10} strokeWidth={2.5} aria-hidden="true" /> : i + 1}</span>
                    <span className="onb-step-label">{label}</span>
                  </li>
                ))}
              </ol>
              <div className="onb-progress-track" role="progressbar" aria-label={`Step ${onboardingStep} of 3`} aria-valuenow={onboardingStep} aria-valuemin={1} aria-valuemax={3}>
                <div className="onb-progress-fill" style={{ width: `${((onboardingStep - 1) / 2) * 100}%` }} />
              </div>
            </div>

            {profileError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{profileError}</p>
              </div>
            )}

            {onboardingStep === 1 && (
              <div className="onb-step-panel">
                <div className="auth-heading-block">
                  <h2 ref={stepHeadingRef} tabIndex={-1} id={titleId} className="auth-title">
                    {t('auth.tellNameTitle')}
                  </h2>
                  <p className="auth-subtitle">
                    {t('auth.tellNameSub')}
                  </p>
                </div>

                <div className="auth-field">
                  <label htmlFor={`${fieldIdPrefix}-onb-name`} className="auth-label">
                    {t('auth.fullNameLabel')} <span className="auth-req" aria-hidden="true">*</span>
                  </label>
                  <input
                    ref={fullNameRef}
                    id={`${fieldIdPrefix}-onb-name`}
                    type="text"
                    autoComplete="name"
                    required
                    value={fullName}
                    onChange={(e) => { setFullName(e.target.value); setFieldErrors((p) => ({ ...p, name: undefined })); }}
                    placeholder="e.g., Minh Nguyen"
                    className={`auth-input${fieldErrors.name ? ' has-error' : ''}`}
                    aria-describedby={fieldErrors.name ? `${fieldIdPrefix}-onb-name-err` : undefined}
                  />
                  {fieldErrors.name && (
                    <p id={`${fieldIdPrefix}-onb-name-err`} className="auth-field-error" role="alert">{fieldErrors.name}</p>
                  )}
                </div>

                <div className="auth-field">
                  <label htmlFor={`${fieldIdPrefix}-onb-age`} className="auth-label">
                    {t('auth.ageLabel')} <span className="auth-req" aria-hidden="true">*</span>
                  </label>
                  <input
                    id={`${fieldIdPrefix}-onb-age`}
                    type="number"
                    inputMode="numeric"
                    min={10}
                    max={110}
                    required
                    value={age}
                    onChange={(e) => { setAge(e.target.value); setFieldErrors((p) => ({ ...p, age: undefined })); }}
                    placeholder="e.g., 22"
                    className={`auth-input${fieldErrors.age ? ' has-error' : ''}`}
                    aria-describedby={fieldErrors.age ? `${fieldIdPrefix}-onb-age-err` : undefined}
                  />
                  {fieldErrors.age && (
                    <p id={`${fieldIdPrefix}-onb-age-err`} className="auth-field-error" role="alert">{fieldErrors.age}</p>
                  )}
                </div>
              </div>
            )}

            {onboardingStep === 2 && (
              <div className="onb-step-panel">
                <div className="auth-heading-block">
                  <h2 ref={stepHeadingRef} tabIndex={-1} id={titleId} className="auth-title">
                    {t('auth.describeRoleTitle')}
                  </h2>
                  <p className="auth-subtitle">
                    {t('auth.describeRoleSub')}
                  </p>
                </div>

                <div
                  className="onb-role-list"
                  role="radiogroup"
                  aria-label="Current role"
                  aria-describedby={fieldErrors.role ? `${fieldIdPrefix}-onb-role-err` : undefined}
                >
                  {ONBOARDING_ROLES.map(({ id, label, sub, Icon }) => {
                    const selected = roleChoice === id;
                    return (
                      <button
                        key={id}
                        type="button"
                        role="radio"
                        aria-checked={selected}
                        className={`onb-role-card ${selected ? 'is-selected' : ''}`}
                        onClick={() => {
                          setRoleChoice(id);
                          setProfileError(null);
                          setFieldErrors((p) => ({ ...p, role: undefined, roleOther: undefined }));
                        }}
                      >
                        <span className="onb-role-icon" aria-hidden="true">
                          <Icon size={17} strokeWidth={1.8} />
                        </span>
                        <span className="onb-role-copy">
                          <strong>{label}</strong>
                          <small>{sub}</small>
                        </span>
                      </button>
                    );
                  })}
                </div>

                {fieldErrors.role && (
                  <p id={`${fieldIdPrefix}-onb-role-err`} className="auth-field-error" role="alert">{fieldErrors.role}</p>
                )}

                {roleChoice === 'other' && (
                  <div className="auth-field">
                    <label htmlFor={`${fieldIdPrefix}-onb-role-other`} className="auth-label">
                      Your role <span className="auth-req" aria-hidden="true">*</span>
                    </label>
                    <input
                      id={`${fieldIdPrefix}-onb-role-other`}
                      type="text"
                      value={roleOtherText}
                      onChange={(e) => { setRoleOtherText(e.target.value); setFieldErrors((p) => ({ ...p, roleOther: undefined })); }}
                      placeholder="e.g., High school researcher, Startup founder"
                      className={`auth-input${fieldErrors.roleOther ? ' has-error' : ''}`}
                      aria-describedby={fieldErrors.roleOther ? `${fieldIdPrefix}-onb-role-other-err` : undefined}
                    />
                    {fieldErrors.roleOther && (
                      <p id={`${fieldIdPrefix}-onb-role-other-err`} className="auth-field-error" role="alert">{fieldErrors.roleOther}</p>
                    )}
                  </div>
                )}

                <div className="auth-field">
                  <label htmlFor={`${fieldIdPrefix}-onb-affil`} className="auth-label">
                    University, lab, or company <span className="auth-optional">(optional)</span>
                  </label>
                  <input
                    id={`${fieldIdPrefix}-onb-affil`}
                    type="text"
                    value={affiliation}
                    onChange={(e) => setAffiliation(e.target.value)}
                    placeholder="e.g., HUST, Stanford AI Lab, Acme Research"
                    className="auth-input"
                  />
                </div>
              </div>
            )}

            {onboardingStep === 3 && (
              <div className="onb-step-panel">
                <div className="auth-heading-block">
                  <h2 ref={stepHeadingRef} tabIndex={-1} id={titleId} className="auth-title">
                    What topics interest you most?
                  </h2>
                  <p className="auth-subtitle">
                    Pick a few. We use them to tailor paper suggestions — you can change them anytime in your profile.
                  </p>
                </div>

                <div
                  className="auth-interest-chips onb-interest-grid"
                  role="group"
                  aria-label="Research topics"
                  aria-describedby={fieldErrors.interests ? `${fieldIdPrefix}-onb-int-err` : undefined}
                >
                  {SUGGESTED_INTERESTS.map((topic) => {
                    const active = selectedTopics.has(topic.toLowerCase());
                    return (
                      <button
                        key={topic}
                        type="button"
                        className={`auth-interest-chip ${active ? 'is-selected' : ''}`}
                        aria-pressed={active}
                        onClick={() => toggleSuggestedInterest(topic)}
                      >
                        {topic}
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    className={`auth-interest-chip is-other-chip ${otherInterestOpen ? 'is-selected' : ''}`}
                    aria-pressed={otherInterestOpen}
                    onClick={() => setOtherInterestOpen((prev) => !prev)}
                  >
                    + Others
                  </button>
                </div>

                {fieldErrors.interests && (
                  <p id={`${fieldIdPrefix}-onb-int-err`} className="auth-field-error" role="alert">{fieldErrors.interests}</p>
                )}

                {otherInterestOpen && (
                  <div className="auth-field">
                    <label htmlFor={`${fieldIdPrefix}-onb-other-interest`} className="auth-label">
                      Other research topic(s)
                    </label>
                    <input
                      id={`${fieldIdPrefix}-onb-other-interest`}
                      type="text"
                      value={otherInterestText}
                      onChange={(e) => setOtherInterestText(e.target.value)}
                      placeholder="e.g., Graph Neural Networks, Quantum ML"
                      className="auth-input"
                    />
                  </div>
                )}
              </div>
            )}

            <div className="auth-account-actions onb-footer-actions">
              {onboardingStep > 1 ? (
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={saving}
                  onClick={() => {
                    setProfileError(null);
                    setFieldErrors({});
                    setOnboardingStep((s) => (s === 3 ? 2 : 1));
                  }}
                >
                  <ArrowLeft size={15} strokeWidth={1.75} aria-hidden="true" />
                  <span>Back</span>
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-secondary auth-signout-btn"
                  onClick={() => void onLogout()}
                >
                  <LogOut size={15} strokeWidth={1.75} aria-hidden="true" />
                  <span>{t('account.signOut')}</span>
                </button>
              )}

              {onboardingStep < 3 ? (
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={handleOnboardingNext}
                >
                  <span>Next</span>
                  <ArrowRight size={15} strokeWidth={1.75} aria-hidden="true" />
                </button>
              ) : (
                <button type="submit" className="btn btn-primary" disabled={saving}>
                  <span>{saving ? 'Saving…' : 'Finish setup'}</span>
                </button>
              )}
            </div>
          </form>
        ) : (
          <MotionConfig reducedMotion="user">
            {tab === 'profile' && (
              <motion.div
                key="profile"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
              >
          <form className="auth-form" onSubmit={handleSaveProfile} noValidate>
            <div className="acct-identity">
              <div className="acct-identity-copy">
                <h2 className="auth-title acct-identity-name">{t('settings.profileTitle')}</h2>
                <p className="acct-identity-email">{t('settings.profileSub')}</p>
              </div>
            </div>

            {profileError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{profileError}</p>
              </div>
            )}

            {savedNotice && (
              <div className="auth-alert is-success" role="status">
                <CheckCircle2 size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{savedNotice}</p>
              </div>
            )}

            <div className="auth-field">
              <label htmlFor={`${fieldIdPrefix}-acct-name`} className="auth-label">
                {t('auth.fullNameLabel')} <span className="auth-req" aria-hidden="true">*</span>
              </label>
              <div className="auth-rename-row">
                <input
                  id={`${fieldIdPrefix}-acct-name`}
                  type="text"
                  value={user.full_name}
                  readOnly
                  disabled
                  className="auth-input is-readonly"
                />
                <button
                  type="button"
                  className="btn btn-secondary btn-sm auth-rename-trigger"
                  disabled={Boolean(nextRenameUnlockAt) || renaming}
                  onClick={() => {
                    setProfileError(null);
                    setSavedNotice(null);
                    setRenameDraft(user.full_name);
                    setRenameOpen((prev) => !prev);
                  }}
                >
                  {t('auth.renameBtn')}
                </button>
              </div>
              {nextRenameUnlockAt ? (
                <p className="auth-field-hint">
                  {t('auth.renameCooldown', {
                    date: new Intl.DateTimeFormat(locale, { dateStyle: 'medium' }).format(
                      new Date(nextRenameUnlockAt * 1000),
                    ),
                  })}
                </p>
              ) : (
                <p className="auth-field-hint">{t('auth.renamePolicy')}</p>
              )}
              {renameOpen && !nextRenameUnlockAt && (
                <div className="auth-rename-editor">
                  <input
                    ref={fullNameRef}
                    aria-label={t('auth.fullNameLabel')}
                    type="text"
                    autoComplete="name"
                    maxLength={100}
                    value={renameDraft}
                    onChange={(e) => setRenameDraft(e.target.value)}
                    placeholder="Dr. Ada Lovelace"
                    className="auth-input"
                  />
                  <div className="auth-reauth-actions">
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={renaming}
                      onClick={() => void handleRenameSubmit()}
                    >
                      {renaming ? t('auth.saving') : t('auth.renameSave')}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={renaming}
                      onClick={() => {
                        setRenameOpen(false);
                        setRenameDraft(user.full_name);
                      }}
                    >
                      {t('ann.cancel')}
                    </button>
                  </div>
                </div>
              )}
            </div>

            <div className="auth-field">
              <label htmlFor={`${fieldIdPrefix}-acct-interests`} className="auth-label">
                {t('settings.interests')} <span className="auth-req" aria-hidden="true">*</span>
              </label>
              <p className="auth-field-hint">{t('settings.interestsHint')}</p>
              <input
                id={`${fieldIdPrefix}-acct-interests`}
                type="text"
                required
                value={researchInterests}
                onChange={(e) => {
                  setResearchInterests(e.target.value);
                  setSavedNotice(null);
                }}
                placeholder="e.g., Mechanistic interpretability, RAG, long-context reasoning"
                className="auth-input"
              />
              <div className="auth-interest-chips" aria-label={t('settings.suggestedTopics')}>
                {SUGGESTED_INTERESTS.map((topic) => {
                  const active = selectedTopics.has(topic.toLowerCase());
                  return (
                    <button
                      key={topic}
                      type="button"
                      className={`auth-interest-chip ${active ? 'is-selected' : ''}`}
                      aria-pressed={active}
                      onClick={() => toggleSuggestedInterest(topic)}
                    >
                      {topic}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="auth-field">
              <label htmlFor={`${fieldIdPrefix}-acct-bio`} className="auth-label">
                {t('settings.background')} <span className="auth-optional">({t('settings.optional')})</span>
              </label>
              <textarea
                id={`${fieldIdPrefix}-acct-bio`}
                rows={2}
                value={personalInfo}
                onChange={(e) => {
                  setPersonalInfo(e.target.value);
                  setSavedNotice(null);
                }}
                placeholder={t('settings.backgroundHint')}
                className="auth-input auth-textarea"
              />
            </div>

            <section className="acct-account-details" aria-label={t('settings.details')}>
              <h3>{t('settings.details')}</h3>
              <dl>
                <div><dt>{t('settings.email')}</dt><dd>{user.email}</dd></div>
                <div><dt>{t('settings.signIn')}</dt><dd>{user.has_password ? t('settings.passwordMethod') : t('settings.connectedMethod')}</dd></div>
              </dl>
            </section>

            <div className="auth-account-actions">
              <button
                type="button"
                className="btn btn-secondary auth-signout-btn"
                onClick={() => void onLogout()}
              >
                <LogOut size={15} strokeWidth={1.75} aria-hidden="true" />
                <span>{t('account.signOut')}</span>
              </button>

              <button type="submit" className="btn btn-primary" disabled={saving || !profileDirty}>
                {saving ? t('auth.saving') : t('auth.saveProfile')}
              </button>
            </div>
          </form>
              </motion.div>
            )}

            {tab === 'security' && (
              <motion.div
                key="security"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
              >
          <div className="auth-form">
            <div className="auth-heading-block">
              <h2 className="auth-title">
                {t('auth.securityTitle')}
              </h2>
              <p className="auth-subtitle">
                {t('auth.securitySub')}
              </p>
            </div>

            {securityError && (
              <div className="auth-alert is-error" role="alert">
                <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{securityError}</p>
              </div>
            )}

            {securityNotice && (
              <div className="auth-alert is-success" role="status">
                <CheckCircle2 size={17} strokeWidth={1.85} aria-hidden="true" />
                <p className="auth-alert-body">{securityNotice}</p>
              </div>
            )}

            {visibleProviders.length > 0 && (
              <section className="auth-security-card" aria-label={t('settings.connectedAccounts')}>
                <div className="auth-security-card-head">
                  <h3 className="auth-section-title">{t('settings.connectedAccounts')}</h3>
                  <p className="auth-field-hint">
                    {t('auth.connectedUnifiedHint')}
                  </p>
                </div>

                {!user.has_password && securityError && (user.providers[0] === 'google' || user.providers[0] === 'github') && (
                  <div className="auth-reauth-actions">
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => void launchOAuthFlow(user.providers[0] as OAuthProvider, 'login', token)}
                    >
                      {t('auth.reverifyOAuthBtn', { provider: providerLabel(user.providers[0] as OAuthProvider) })}
                    </button>
                  </div>
                )}

                {user.connected_accounts && user.connected_accounts.length > 0 && (
                  <div className="auth-connected-identities">
                    {user.connected_accounts.map((acc, idx) => (
                      <div key={`${acc.provider}-${acc.email || acc.display_name}-${idx}`} className="auth-provider-row is-linked-detail">
                        <div className="auth-provider-meta">
                          <span className="auth-provider-icon" aria-hidden="true">
                            {acc.provider === 'google' ? (
                              <GoogleMarkSvg size={16} />
                            ) : (
                              <GitHubMarkSvg size={16} />
                            )}
                          </span>
                          <div className="auth-provider-text">
                            <span className="auth-provider-name">{providerLabel(acc.provider as OAuthProvider)}</span>
                            {(acc.email || acc.display_name) && (
                              <span className="auth-provider-sub">{acc.email || acc.display_name}</span>
                            )}
                          </div>
                        </div>
                        <span className="auth-status-pill is-connected">{t('settings.connected')}</span>
                      </div>
                    ))}
                  </div>
                )}

                <div className="auth-provider-list">
                  {visibleProviders.map((provider) => {
                    const linked = user.providers.includes(provider);
                    const busy = linkingProvider === provider;
                    return (
                      <div key={provider} className="auth-provider-row">
                        <div className="auth-provider-meta">
                          <span className="auth-provider-icon" aria-hidden="true">
                            {provider === 'google' ? (
                              <GoogleMarkSvg size={18} />
                            ) : (
                              <GitHubMarkSvg size={18} />
                            )}
                          </span>
                          <span className="auth-provider-name">{providerLabel(provider)}</span>
                        </div>

                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={linkingProvider !== null}
                          onClick={() => void handleConnectProvider(provider)}
                        >
                          {busy ? (
                            <>
                              <span className="spinner-ring spinner-ring-xs" aria-hidden="true" />
                              <span>{t('settings.connecting')}</span>
                            </>
                          ) : (
                            <>
                              <Link2 size={14} strokeWidth={1.8} aria-hidden="true" />
                              <span>{linked ? t('auth.connectAnother') : t('settings.connect')}</span>
                            </>
                          )}
                        </button>
                      </div>
                    );
                  })}
                </div>

                {pendingLinkProvider && (
                  <form className="auth-reauth-box" onSubmit={handleReauthAndLink} noValidate>
                    <p className="auth-reauth-title">
                      {t('settings.confirmLink', { provider: providerLabel(pendingLinkProvider) })}
                    </p>
                    <div className="auth-reauth-controls">
                      <PasswordInput
                        inputRef={reauthPasswordRef}
                        id={`${fieldIdPrefix}-reauth-password`}
                        name="reauth_password"
                        value={reauthPassword}
                        onChange={setReauthPassword}
                        autoComplete="current-password"
                        required
                        placeholder={t('settings.currentPassword')}
                      />
                      <div className="auth-reauth-actions">
                        <button
                          type="submit"
                          className="btn btn-primary btn-sm"
                          disabled={linkingProvider !== null}
                        >
                          {linkingProvider ? t('settings.verifying') : t('settings.continueProvider', { provider: providerLabel(pendingLinkProvider) })}
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={linkingProvider !== null}
                          onClick={() => {
                            setPendingLinkProvider(null);
                            setReauthPassword('');
                          }}
                        >
                          {t('ann.cancel')}
                        </button>
                      </div>
                    </div>
                  </form>
                )}
              </section>
            )}

            <section className="auth-security-card" aria-label={t('settings.changePassword')}>
              <form className="auth-form" onSubmit={handleChangePassword} noValidate>
                <div className="auth-security-card-head">
                  <h3 className="auth-section-title">
                    {user.has_password ? t('settings.changePassword') : t('settings.setPassword')}
                  </h3>
                  <p className="auth-field-hint">
                    {user.has_password
                      ? t('settings.passwordChangeHint')
                      : t('settings.passwordSetHint')}
                  </p>
                </div>

                {user.has_password && (
                  <div className="auth-field">
                    <label htmlFor={`${fieldIdPrefix}-curr-pw`} className="auth-label">
                      {t('settings.currentPassword')}
                    </label>
                    <PasswordInput
                      id={`${fieldIdPrefix}-curr-pw`}
                      name="current_password"
                      value={currentPassword}
                      onChange={setCurrentPassword}
                      autoComplete="current-password"
                      required
                      placeholder={t('settings.currentPassword')}
                    />
                  </div>
                )}

                <div className="auth-field">
                  <label htmlFor={`${fieldIdPrefix}-new-pw`} className="auth-label">
                    {t('settings.newPassword')}
                  </label>
                  <PasswordInput
                    id={`${fieldIdPrefix}-new-pw`}
                    name="new_password"
                    value={newPassword}
                    onChange={setNewPassword}
                    autoComplete="new-password"
                    minLength={12}
                    required
                    placeholder={t('auth.passwordPlaceholder')}
                  />
                </div>

                <div className="auth-account-actions">
                  <button
                    type="button"
                    className="btn btn-secondary auth-signout-btn"
                    onClick={() => void onLogout()}
                  >
                    <LogOut size={15} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('account.signOut')}</span>
                  </button>

                  <button type="submit" className="btn btn-primary" disabled={passwordSubmitting}>
                    {passwordSubmitting
                      ? t('settings.updating')
                      : user.has_password
                        ? t('settings.updatePassword')
                        : t('settings.setPassword')}
                  </button>
                </div>
              </form>
            </section>
          </div>
              </motion.div>
            )}
            {tab === 'preferences' && (
              <motion.div
                key="preferences"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
              >
                <AccountPreferences />
              </motion.div>
            )}
          </MotionConfig>
        )}
        </div>
      </div>
    </div>
  );
};

interface ForcePasswordChangeModalProps {
  user: AuthUser;
  token: string;
  onCompleted: (nextToken: string, nextUser: AuthUser) => Promise<void>;
  onLogout: () => void | Promise<void>;
}

export const ForcePasswordChangeModal: React.FC<ForcePasswordChangeModalProps> = ({
  user,
  token,
  onCompleted,
  onLogout,
}) => {
  const titleId = useId();
  const prefix = useId();
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!currentPassword) {
      setError('Enter your current temporary password.');
      return;
    }
    if (newPassword.length < 12) {
      setError(`Choose a strong new password of at least 12 characters (${12 - newPassword.length} more needed).`);
      return;
    }
    if (newPassword === currentPassword) {
      setError('Your new password must differ from your temporary initial password.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('New password and confirmation do not match.');
      return;
    }
    setSubmitting(true);
    try {
      const updated = await changePassword(token, {
        current_password: currentPassword,
        password: newPassword,
      });
      await onCompleted(updated.token, updated.user);
    } catch (err) {
      setError(
        err instanceof AccountApiError
          ? err.detail
          : 'Unable to update your password right now. Please try again.',
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-backdrop" role="presentation">
      <div
        className="auth-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="auth-dialog-header">
          <div className="auth-brand-row">
            <span className="auth-brand-icon" aria-hidden="true">
              <BrandLogo size={18} />
            </span>
            <span className="auth-brand-label">Semagist · Administrator Security</span>
          </div>
        </div>

        <form className="auth-form" onSubmit={handleSubmit} noValidate>
          <div className="auth-heading-block">
            <div className="auth-verify-badge">
              <KeyRound size={15} strokeWidth={1.85} aria-hidden="true" />
              <span>Required first-login rotation</span>
            </div>
            <h2 id={titleId} className="auth-title">
              Set a new administrator password
            </h2>
            <p className="auth-subtitle">
              Before accessing <strong>{user.email}</strong> or the admin workspace, replace the initial temporary password with your private passphrase.
            </p>
          </div>

          {error && (
            <div className="auth-alert is-error" role="alert">
              <AlertCircle size={17} strokeWidth={1.85} aria-hidden="true" />
              <div>
                <p className="auth-alert-title">Password rotation required</p>
                <p className="auth-alert-body">{error}</p>
              </div>
            </div>
          )}

          <div className="auth-field">
            <label htmlFor={`${prefix}-curr`} className="auth-label">
              Current temporary password
            </label>
            <PasswordInput
              id={`${prefix}-curr`}
              name="current_password"
              value={currentPassword}
              onChange={setCurrentPassword}
              autoComplete="current-password"
              required
              placeholder="Enter initial password"
            />
          </div>

          <div className="auth-field">
            <label htmlFor={`${prefix}-next`} className="auth-label">
              New passphrase (12+ characters)
            </label>
            <PasswordInput
              id={`${prefix}-next`}
              name="new_password"
              value={newPassword}
              onChange={setNewPassword}
              autoComplete="new-password"
              minLength={12}
              required
              placeholder="At least 12 characters"
            />
          </div>

          <div className="auth-field">
            <label htmlFor={`${prefix}-confirm`} className="auth-label">
              Confirm new passphrase
            </label>
            <PasswordInput
              id={`${prefix}-confirm`}
              name="confirm_password"
              value={confirmPassword}
              onChange={setConfirmPassword}
              autoComplete="new-password"
              minLength={12}
              required
              placeholder="Re-enter new passphrase"
            />
          </div>

          <div className="auth-account-actions">
            <button type="submit" className="btn btn-primary btn-block" disabled={submitting}>
              {submitting ? 'Updating passphrase…' : 'Update passphrase & continue'}
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={submitting}
              onClick={() => void onLogout()}
            >
              <LogOut size={15} strokeWidth={1.75} aria-hidden="true" />
              <span>Sign out</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
