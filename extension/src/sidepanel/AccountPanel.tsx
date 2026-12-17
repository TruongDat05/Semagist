import React, { useEffect, useState, useCallback } from 'react';
import { readAccountToken } from '../api/account-session';
import { ApiClient } from '../api/client';
import { AccountProfile, CreditSummary, ResearchMemory } from '../api/types';
import {
  IconExternalLink,
  IconLogo,
  IconMoon,
  IconRefresh,
  IconReset,
  IconSun,
} from './Icons';
import {
  computeCreditProgressPct,
  formatCreditsCount,
  getBackendOrigin,
  isUnlimitedAccount,
  resolvePlanLabel,
} from './credits';
import {
  AppearancePreferences,
  ThemePreset,
  normalizeThemePreset,
  loadAppearancePreferences,
  saveAppearancePreferences,
  applyAppearanceToDOM,
  getDefaultPreset,
} from './theme';

const THEME_PRESET_CARDS: Array<{
  id: ThemePreset;
  label: string;
  description: string;
  previewClass: string;
  dotClass: string;
  lineClass: string;
  icon: React.ReactNode;
}> = [
  {
    id: 'light',
    label: 'White',
    description: 'Warm archival paper, deep ink',
    previewClass: 'preset-preview-light',
    dotClass: 'preview-dot-light',
    lineClass: 'preview-line',
    icon: <IconSun size={14} />,
  },
  {
    id: 'dark',
    label: 'Black',
    description: 'Obsidian slate canvas, crisp ink',
    previewClass: 'preset-preview-dark',
    dotClass: 'preview-dot-dark',
    lineClass: 'preview-line preview-line-dark',
    icon: <IconMoon size={14} />,
  },
];

interface Props {
  client: ApiClient;
  account: AccountProfile;
  onSaved: (account: AccountProfile) => void;
  refresh: () => Promise<void>;
  onboarding?: boolean;
  appearance?: AppearancePreferences;
  onAppearanceChange?: (prefs: AppearancePreferences) => void;
  credits?: CreditSummary | null;
  onRefreshCredits?: () => Promise<void> | void;
}

export function AccountPanel({
  client,
  account,
  onSaved,
  refresh,
  onboarding = false,
  appearance: propAppearance,
  onAppearanceChange,
  credits: propCredits,
  onRefreshCredits,
}: Props) {
  const [name, setName] = useState(account.name);
  const [area, setArea] = useState(account.research_area);
  const [nationality, setNationality] = useState(account.nationality);
  const [remember, setRemember] = useState(account.memory_enabled);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [memories, setMemories] = useState<ResearchMemory[]>([]);
  const [localCredits, setLocalCredits] = useState<CreditSummary | null>(propCredits ?? null);
  const [note, setNote] = useState('');
  const [editing, setEditing] = useState<string | null>(null);
  const [editText, setEditText] = useState('');

  useEffect(() => {
    if (propCredits) setLocalCredits(propCredits);
  }, [propCredits]);

  const credits = propCredits ?? localCredits;

  const [prefs, setPrefs] = useState<AppearancePreferences>(() => {
    if (propAppearance) return propAppearance;
    const attr =
      typeof document !== 'undefined' ? document.documentElement.getAttribute('data-theme') : null;
    return getDefaultPreset(normalizeThemePreset(attr) ?? 'light');
  });

  useEffect(() => {
    if (propAppearance) {
      setPrefs(propAppearance);
    } else {
      void loadAppearancePreferences().then((loaded) => setPrefs(loaded));
    }
  }, [propAppearance]);

  const updatePreferences = useCallback(
    (next: AppearancePreferences) => {
      setPrefs(next);
      applyAppearanceToDOM(next);
      void saveAppearancePreferences(next);
      onAppearanceChange?.(next);
    },
    [onAppearanceChange]
  );

  const handleThemeChange = (theme: ThemePreset) => {
    updatePreferences({
      ...prefs,
      theme,
      accentColor: '',
      textColor: '',
      fontFamily: 'inter',
    });
  };

  const handleResetPreferences = () => {
    updatePreferences(getDefaultPreset(prefs.theme));
  };

  const reload = async () => setMemories(await client.getMemories());
  useEffect(() => {
    if (!onboarding) reload().catch((e) => setError(e.message));
  }, [client, account.owner_id, onboarding]);

  const fetchCreditsNow = useCallback(async () => {
    try {
      const clientWithCredits = client as unknown as { getCredits?: () => Promise<CreditSummary> };
      if (typeof clientWithCredits.getCredits === 'function') {
        const data = await clientWithCredits.getCredits();
        if (data && typeof data.available_credits === 'number') {
          setLocalCredits(data);
        }
        return;
      }
      const origin = getBackendOrigin();
      const token = await readAccountToken(origin);
      if (!token || typeof fetch !== 'function') return;
      const res = await fetch(`${origin}/api/v1/credits`, {
        headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
      });
      if (!res.ok) return;
      const data = (await res.json()) as CreditSummary;
      if (typeof data?.available_credits === 'number') setLocalCredits(data);
    } catch {
      // Supplemental balance summary never blocks settings or tests.
    }
  }, [client]);

  useEffect(() => {
    if (onboarding || propCredits) return;
    void fetchCreditsNow();
  }, [onboarding, propCredits, fetchCreditsNow, account.owner_id]);

  useEffect(() => {
    if (account.name) setName(account.name);
  }, [account.name]);

  const action = async (task: () => Promise<void>) => {
    setBusy(true);
    setError('');
    setStatus('');
    try {
      await task();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const displayName =
    account.identities?.[0]?.display_name ||
    account.name ||
    account.verified_email?.split('@')[0] ||
    'Researcher';
  const initials = displayName
    .split(/\s+/)
    .filter(Boolean)
    .map((part) => part[0])
    .slice(0, 2)
    .join('')
    .toUpperCase();
  const unlimited = isUnlimitedAccount(account, credits);
  const planLabel = resolvePlanLabel(credits, unlimited);
  const progressPct = computeCreditProgressPct(credits, unlimited);

  return (
    <section
      className={`account-panel ${onboarding ? 'onboarding-panel' : ''}`}
      aria-label={onboarding ? 'Research profile setup' : 'Account, credits, and memory'}
    >
      {onboarding && (
        <div className="onboarding-intro">
          <div className="onboarding-brand-mark">
            <IconLogo size={26} />
          </div>
          <h1>Welcome to Semagist</h1>
          <p>
            An evidence-grounded research assistant that reads, cites, and remembers your scientific inquiry.
          </p>
        </div>
      )}

      {!onboarding && (
        <section className="settings-card account-overview-card" aria-label="Account and credits">
          <div className="account-overview-head">
            <span className="account-overview-avatar" aria-hidden="true">
              {initials || 'P'}
            </span>
            <div className="account-overview-identity">
              <div className="account-overview-name-row">
                <h2>{displayName}</h2>
                <span className="badge badge-neutral">{planLabel}</span>
              </div>
              <p className="description">
                {account.verified_email || account.research_area || 'Verified Semagist account'}
              </p>
            </div>
          </div>

          <div className="credits-summary-card" aria-label="Credits and plan">
            <div className="credits-summary-top">
              <span className="credits-summary-label">Available credits</span>
              <div className="credits-summary-value-row">
                <strong className="credits-summary-value">
                  {unlimited
                    ? 'Unlimited (∞ RC)'
                    : credits
                      ? `${formatCreditsCount(credits.available_credits)} RC`
                      : '—'}
                </strong>
                <button
                  type="button"
                  className="icon-control-btn icon-control-btn-xs"
                  onClick={() => {
                    if (onRefreshCredits) void onRefreshCredits();
                    else void fetchCreditsNow();
                  }}
                  aria-label="Refresh credit balance"
                  title="Refresh credit balance"
                >
                  <IconRefresh size={12} />
                </button>
              </div>
            </div>

            <div className="account-pop-track" aria-hidden="true">
              <div className="account-pop-fill" style={{ width: `${progressPct}%` }} />
            </div>

            {credits ? (
              <div className="credits-quota-lines">
                {credits.held_credits && credits.held_credits > 0 && !unlimited ? (
                  <span>{formatCreditsCount(credits.held_credits)} RC held in active runs</span>
                ) : null}
                {credits.plan?.expires_at && !unlimited ? (
                  <span>
                    Plan expires {new Date(credits.plan.expires_at * 1000).toLocaleDateString()}
                  </span>
                ) : null}
                {credits.quotas && (
                  <span>
                    {unlimited
                      ? '5h & 7d quotas: Unlimited'
                      : `5h: ${(credits.quotas['5h']?.remaining ?? 0).toLocaleString()} / ${(credits.quotas['5h']?.limit ?? 0).toLocaleString()} · 7d: ${(credits.quotas['7d']?.remaining ?? 0).toLocaleString()} / ${(credits.quotas['7d']?.limit ?? 0).toLocaleString()} tokens`}
                  </span>
                )}
              </div>
            ) : (
              <p className="description">
                View your Research Credits balance, rolling 5h/7d quotas, and promo redemption on the web dashboard.
              </p>
            )}

            <div className="account-actions">
              <a
                href={`${getBackendOrigin()}/workspace?usage=1`}
                target="_blank"
                rel="noreferrer"
                className="btn btn-secondary btn-sm"
              >
                <span>Usage dashboard</span>
                <IconExternalLink size={12} />
              </a>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => void chrome.runtime.sendMessage({ type: 'OPEN_WORKSPACE' })}
              >
                Open workspace
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                disabled={busy}
                onClick={() =>
                  void action(async () => {
                    await client.signOut();
                    await refresh();
                  })
                }
              >
                Sign out
              </button>
            </div>
          </div>
        </section>
      )}

      {!account.verified_email && (
        <div className="settings-section-block">
          <div className="settings-heading">
            <h2>{onboarding ? 'Your research profile' : 'Research profile'}</h2>
            <p className="description">
              Personalize explanations and keep useful research context across sessions.
            </p>
          </div>
          <form
            className="profile-form"
            onSubmit={(event) => {
              event.preventDefault();
              void action(async () => {
                const saved = await client.updateProfile({
                  name,
                  research_area: area,
                  nationality,
                  memory_enabled: remember,
                });
                onSaved(saved);
                setStatus('Profile saved.');
              });
            }}
          >
            <label className="form-label">
              Name
              <input
                autoFocus={onboarding}
                autoComplete="name"
                required
                maxLength={100}
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="text-input"
              />
            </label>
            <label className="form-label">
              Research area
              <textarea
                required
                maxLength={500}
                rows={2}
                value={area}
                onChange={(e) => setArea(e.target.value)}
                className="text-input"
                placeholder="For example, retrieval-augmented generation and table reasoning"
              />
            </label>
            <label className="form-label">
              Nationality
              <input
                autoComplete="country-name"
                required
                maxLength={100}
                value={nationality}
                onChange={(e) => setNationality(e.target.value)}
                className="text-input"
                placeholder="Enter your nationality"
              />
            </label>
            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={remember}
                onChange={(e) => setRemember(e.target.checked)}
              />
              <span>Remember important research context across sessions</span>
            </label>
            <p className="description">
              Session history stays with each chat. Long-term memory keeps important notes with their sources; you can edit or delete them in Settings.
            </p>
            <button className="btn btn-primary" disabled={busy} type="submit">
              {busy ? 'Saving…' : onboarding ? 'Start researching' : 'Save profile'}
            </button>
          </form>
        </div>
      )}

      {/* Minimal Black & White Appearance Section */}
      <section className="settings-section appearance-section" aria-label="Appearance and theme">
        <div className="section-header-row">
          <div>
            <h3>Appearance</h3>
            <p className="description">Warm archival paper &amp; dark slate reading modes with Inter typography.</p>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm reset-defaults-btn"
            onClick={handleResetPreferences}
            title="Reset theme and font size to default preset"
            aria-label="Reset appearance to defaults"
          >
            <IconReset size={13} />
            <span>Reset</span>
          </button>
        </div>

        <div className="customizer-group">
          <span className="customizer-label" id="preset-theme-label">
            Theme
          </span>
          <div className="preset-toggle-grid" role="radiogroup" aria-labelledby="preset-theme-label">
            {THEME_PRESET_CARDS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                role="radio"
                aria-checked={prefs.theme === preset.id}
                className={`preset-card ${prefs.theme === preset.id ? 'selected' : ''}`}
                onClick={() => handleThemeChange(preset.id)}
              >
                <div className={`preset-preview ${preset.previewClass}`}>
                  <span className={`preview-accent-dot ${preset.dotClass}`} />
                  <span className={preset.lineClass} />
                </div>
                <div className="preset-info">
                  <div className="preset-name">
                    {preset.icon}
                    <span>{preset.label}</span>
                  </div>
                  <small>{preset.description}</small>
                </div>
              </button>
            ))}
          </div>
        </div>

        <div className="customizer-group">
          <div className="customizer-label-row">
            <span className="customizer-label" id="font-size-label">
              Reading Text Size
            </span>
            <span className="customizer-value-pill">{prefs.fontSize}px</span>
          </div>
          <div className="font-size-slider-row">
            <button
              type="button"
              className="btn btn-secondary btn-sm size-step-btn"
              disabled={prefs.fontSize <= 12}
              onClick={() => updatePreferences({ ...prefs, fontSize: Math.max(12, prefs.fontSize - 0.5) })}
              aria-label="Decrease font size"
            >
              A-
            </button>
            <input
              type="range"
              id="font-size-slider"
              min="12"
              max="18"
              step="0.5"
              value={prefs.fontSize}
              onChange={(e) => updatePreferences({ ...prefs, fontSize: parseFloat(e.target.value) })}
              className="size-slider"
              aria-labelledby="font-size-label"
              aria-valuemin={12}
              aria-valuemax={18}
              aria-valuenow={prefs.fontSize}
            />
            <button
              type="button"
              className="btn btn-secondary btn-sm size-step-btn"
              disabled={prefs.fontSize >= 18}
              onClick={() => updatePreferences({ ...prefs, fontSize: Math.min(18, prefs.fontSize + 0.5) })}
              aria-label="Increase font size"
            >
              A+
            </button>
          </div>
        </div>
      </section>

      {!onboarding && (
        <section className="settings-section" aria-label="Long-term research memory">
          <h3>
            Long-term memory <span className="badge badge-neutral">{memories.length}</span>
          </h3>
          <p className="description">
            Only relevant memories are used in a new chat. Paper findings keep their original source.
          </p>
          <form
            className="memory-add"
            onSubmit={(e) => {
              e.preventDefault();
              void action(async () => {
                await client.addMemory(note);
                setNote('');
                await reload();
              });
            }}
          >
            <label className="sr-only" htmlFor="memory-note">
              New research memory
            </label>
            <textarea
              id="memory-note"
              className="text-input"
              rows={2}
              minLength={12}
              maxLength={2000}
              required
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="A research goal, preference or important note…"
            />
            <button className="btn btn-secondary" disabled={busy || note.trim().length < 12}>
              Save memory
            </button>
          </form>
          {!memories.length && (
            <p className="empty-state-copy">
              No long-term memories yet. Important research context can be saved as you chat.
            </p>
          )}
          <ul className="memory-list">
            {memories.map((memory) => (
              <li key={memory.memory_id} className="memory-item">
                {editing === memory.memory_id ? (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      void action(async () => {
                        await client.updateMemory(memory.memory_id, editText);
                        setEditing(null);
                        await reload();
                      });
                    }}
                  >
                    <label className="sr-only" htmlFor={'edit-' + memory.memory_id}>
                      Edit research memory
                    </label>
                    <textarea
                      id={'edit-' + memory.memory_id}
                      className="text-input"
                      required
                      minLength={12}
                      maxLength={2000}
                      value={editText}
                      onChange={(e) => setEditText(e.target.value)}
                    />
                    <div className="account-actions">
                      <button className="btn btn-secondary btn-sm" disabled={busy}>
                        Save
                      </button>
                      <button
                        className="btn btn-ghost btn-sm"
                        type="button"
                        onClick={() => setEditing(null)}
                      >
                        Cancel
                      </button>
                    </div>
                  </form>
                ) : (
                  <p>{memory.text}</p>
                )}
                <div className="memory-meta">
                  {memory.source_url ? (
                    <a href={memory.source_url} target="_blank" rel="noreferrer">
                      {memory.source_label}
                    </a>
                  ) : (
                    <span>{memory.source_label}</span>
                  )}
                  <span className="memory-item-actions">
                    <button
                      type="button"
                      className="text-action"
                      disabled={busy}
                      onClick={() => {
                        setEditing(memory.memory_id);
                        setEditText(memory.text);
                      }}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className="text-action danger-action"
                      disabled={busy}
                      onClick={() =>
                        void action(async () => {
                          await client.deleteMemory(memory.memory_id);
                          await reload();
                        })
                      }
                    >
                      Forget
                    </button>
                  </span>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {error && (
        <p className="alert alert-danger" role="alert">
          {error}
        </p>
      )}
      {status && (
        <p className="description" role="status">
          {status}
        </p>
      )}
      {onboarding && (
        <p className="onboarding-privacy">
          Your profile is stored with this backend. Nationality does not determine the language or content of answers.
        </p>
      )}
    </section>
  );
}

export async function claimLegacyStorage(owner: string) {
  if (typeof chrome === 'undefined' || !chrome.storage?.local) return;
  const entries = await chrome.storage.local.get(null);
  if (entries.semagist_legacy_owner) return;
  const migrated: Record<string, unknown> = { semagist_legacy_owner: owner };
  for (const [key, value] of Object.entries(entries)) {
    const prefix = ['semagist_chat_', 'semagist_paper_'].find((prefix) => key.startsWith(prefix));
    if (prefix && !/^(anon_|account_)/.test(key.slice(prefix.length)))
      migrated[prefix + owner + ':' + key.slice(prefix.length)] = value;
  }
  await chrome.storage.local.set(migrated);
}
