import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { CheckCircle2, ShieldAlert, ShieldCheck, X } from 'lucide-react';
import type { UserRole } from '../account-api.ts';
import {
  AdminApiError,
  fetchAdminUserDetail,
  updateAdminUserLimits,
  updateAdminUserProfile,
  updateAdminUserRole,
  updateAdminUserStatus,
  type AdminUserLimits,
  type UserDetailResponse,
} from './admin-api.ts';
import { AdminUserActivity } from './AdminUserActivity.tsx';
import { formatCompactNumber, formatUsd, formatVnd, type CurrencyView } from './AdminCharts.tsx';

/** Focus trap, Escape dismissal, body scroll lock, and focus restoration for modal dialogs/drawers. */
export function useDialogFocusTrap(
  isOpen: boolean,
  onClose: () => void,
  initialFocusRef: React.RefObject<HTMLElement | null>,
) {
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!isOpen) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    initialFocusRef.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key === 'Tab') {
        const dialog = initialFocusRef.current?.closest('[role="dialog"]');
        const controls = Array.from(
          dialog?.querySelectorAll<HTMLElement>(
            'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]',
          ) ?? [],
        ).filter((el) => el.getClientRects().length > 0);
        if (controls.length === 0) {
          event.preventDefault();
          return;
        }
        const first = controls[0];
        const last = controls[controls.length - 1];
        const next = event.shiftKey ? last : first;
        if (!dialog?.contains(document.activeElement) || document.activeElement === (event.shiftKey ? first : last)) {
          event.preventDefault();
          next.focus();
        }
      }
    };

    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', onKeyDown, true);
      if (previousFocus?.isConnected) previousFocus.focus();
    };
  }, [isOpen, initialFocusRef]);
}

interface AdminUserDrawerProps {
  token: string;
  accountId: string;
  viewerRole: UserRole;
  viewerId: string;
  currency: CurrencyView;
  activityRate?: number; activityRange?: string; activityDateFrom?: string; activityDateTo?: string; activityTimezone?: string;
  onClose: () => void;
  onMutated: () => void;
}

function parseOptionalInt(val: string): number | null {
  const trimmed = val.trim();
  if (!trimmed) return null;
  const parsed = Number.parseInt(trimmed, 10);
  return Number.isFinite(parsed) ? parsed : null;
}

function parseOptionalFloat(val: string): number | null {
  const trimmed = val.trim();
  if (!trimmed) return null;
  const parsed = Number.parseFloat(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

export const AdminUserDrawer: React.FC<AdminUserDrawerProps> = ({
  token,
  accountId,
  viewerRole,
  viewerId,
  currency,
  activityRate=25400, activityRange='30d', activityDateFrom='', activityDateTo='', activityTimezone='UTC',
  onClose,
  onMutated,
}) => {
  const titleId = useId();
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  useDialogFocusTrap(true, onClose, closeBtnRef);

  const [drawerTab,setDrawerTab] = useState<'activity'|'settings'>('activity');
  const [detail, setDetail] = useState<UserDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const [roleValue, setRoleValue] = useState<UserRole>('user');
  const [fullNameDraft, setFullNameDraft] = useState('');
  const [usernameDraft, setUsernameDraft] = useState('');
  const [suspendReason, setSuspendReason] = useState('');
  const [limitsDraft, setLimitsDraft] = useState({
    daily_agent_turns_limit: '',
    daily_new_indexes_limit: '',
    daily_semantic_retrievals_limit: '',
    daily_token_limit: '',
    monthly_token_limit: '',
    daily_cost_limit_usd: '',
    monthly_cost_limit_usd: '',
  });

  const loadDetail = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchAdminUserDetail(token, accountId, signal);
      if (signal?.aborted) return;
      setDetail(data);
      setRoleValue(data.user.role);
      setFullNameDraft(data.user.full_name || '');
      setUsernameDraft(data.user.username || '');
      const lim = data.user.limits;
      setLimitsDraft({
        daily_agent_turns_limit: lim.daily_agent_turns_limit !== null ? String(lim.daily_agent_turns_limit) : '',
        daily_new_indexes_limit: lim.daily_new_indexes_limit !== null ? String(lim.daily_new_indexes_limit) : '',
        daily_semantic_retrievals_limit:
          lim.daily_semantic_retrievals_limit !== null ? String(lim.daily_semantic_retrievals_limit) : '',
        daily_token_limit: lim.daily_token_limit !== null ? String(lim.daily_token_limit) : '',
        monthly_token_limit: lim.monthly_token_limit !== null ? String(lim.monthly_token_limit) : '',
        daily_cost_limit_usd: lim.daily_cost_limit_usd !== null ? String(lim.daily_cost_limit_usd) : '',
        monthly_cost_limit_usd: lim.monthly_cost_limit_usd !== null ? String(lim.monthly_cost_limit_usd) : '',
      });
    } catch (err) {
      if (signal?.aborted) return;
      setError(err instanceof AdminApiError ? err.detail : 'Unable to load account details.');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [token, accountId]);

  useEffect(() => {
    const controller = new AbortController();
    void loadDetail(controller.signal);
    return () => controller.abort();
  }, [loadDetail]);

  const handleToggleStatus = async (nextActive: boolean) => {
    setBusyAction('status');
    setError(null);
    setNotice(null);
    try {
      await updateAdminUserStatus(token, accountId, {
        is_active: nextActive,
        reason: suspendReason.trim(),
      });
      setNotice(nextActive ? 'Account reactivated.' : 'Account suspended and active sessions revoked.');
      setSuspendReason('');
      await loadDetail();
      onMutated();
    } catch (err) {
      setError(err instanceof AdminApiError ? err.detail : 'Unable to update account status.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleRoleSave = async () => {
    setBusyAction('role');
    setError(null);
    setNotice(null);
    try {
      await updateAdminUserRole(token, accountId, roleValue);
      setNotice(`Role updated to ${roleValue}.`);
      await loadDetail();
      onMutated();
    } catch (err) {
      setError(err instanceof AdminApiError ? err.detail : 'Unable to update role.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleProfileSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyAction('profile');
    setError(null);
    setNotice(null);
    try {
      await updateAdminUserProfile(token, accountId, {
        full_name: fullNameDraft.trim(),
        username: usernameDraft.trim().replace(/^@+/, ''),
      });
      setNotice('Display name and searchable username saved.');
      await loadDetail();
      onMutated();
    } catch (err) {
      setError(err instanceof AdminApiError ? err.detail : 'Unable to save display name / username.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleLimitsSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyAction('limits');
    setError(null);
    setNotice(null);
    const payload: AdminUserLimits = {
      daily_agent_turns_limit: parseOptionalInt(limitsDraft.daily_agent_turns_limit),
      daily_new_indexes_limit: parseOptionalInt(limitsDraft.daily_new_indexes_limit),
      daily_semantic_retrievals_limit: parseOptionalInt(limitsDraft.daily_semantic_retrievals_limit),
      daily_token_limit: parseOptionalInt(limitsDraft.daily_token_limit),
      monthly_token_limit: parseOptionalInt(limitsDraft.monthly_token_limit),
      daily_cost_limit_usd: parseOptionalFloat(limitsDraft.daily_cost_limit_usd),
      monthly_cost_limit_usd: parseOptionalFloat(limitsDraft.monthly_cost_limit_usd),
    };
    try {
      await updateAdminUserLimits(token, accountId, payload);
      setNotice('Per-user quotas and cost limits updated.');
      await loadDetail();
      onMutated();
    } catch (err) {
      setError(err instanceof AdminApiError ? err.detail : 'Unable to save user limits.');
    } finally {
      setBusyAction(null);
    }
  };

  const user = detail?.user;
  const isSelf = accountId === viewerId;

  return (
    <div className="admin-drawer-backdrop" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <aside className="admin-drawer" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <div className="admin-drawer-head">
          <div>
            <p className="admin-eyebrow">Account details</p>
            <h2 id={titleId} className="admin-drawer-title">
              {user ? user.full_name || user.email : 'Loading account…'}
            </h2>
            {user && (
              <p className="admin-drawer-sub">
                {user.email} · <span className="admin-mono">{user.account_id}</span>
              </p>
            )}
          </div>
          <button ref={closeBtnRef} type="button" className="icon-btn" onClick={onClose} aria-label="Close drawer">
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        {error && (
          <div className="admin-banner is-danger" role="alert">
            <ShieldAlert size={16} aria-hidden="true" />
            <span>{error}</span>
          </div>
        )}
        {notice && (
          <div className="admin-banner is-success" role="status">
            <CheckCircle2 size={16} aria-hidden="true" />
            <span>{notice}</span>
          </div>
        )}

        {loading && !detail ? (
          <div className="admin-drawer-loading" role="status">Loading account metrics…</div>
        ) : user && detail ? (
          <div className="admin-drawer-body">
            <div className="insight-tabs insight-drawer-tabs" role="tablist" aria-label="Account details" onKeyDown={event=>{
              if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
              event.preventDefault();
              const next=event.key==='Home'?'activity':event.key==='End'?'settings':drawerTab==='activity'?'settings':'activity';
              setDrawerTab(next);document.getElementById(`account-${next}-tab`)?.focus();
            }}>
              <button type="button" id="account-activity-tab" role="tab" tabIndex={drawerTab==='activity'?0:-1} aria-selected={drawerTab==='activity'} aria-controls="account-activity-panel" className={drawerTab==='activity'?'is-active':''} onClick={()=>setDrawerTab('activity')}>Activity</button>
              <button type="button" id="account-settings-tab" role="tab" tabIndex={drawerTab==='settings'?0:-1} aria-selected={drawerTab==='settings'} aria-controls="account-settings-panel" className={drawerTab==='settings'?'is-active':''} onClick={()=>setDrawerTab('settings')}>Account settings</button>
            </div>
            <div id="account-activity-panel" role="tabpanel" aria-labelledby="account-activity-tab" hidden={drawerTab!=='activity'}>
              {drawerTab==='activity'&&<AdminUserActivity token={token} accountId={accountId} currency={currency} rate={activityRate} range={activityRange} dateFrom={activityDateFrom} dateTo={activityDateTo} timezone={activityTimezone}/>}
            </div>
            <div id="account-settings-panel" role="tabpanel" aria-labelledby="account-settings-tab" hidden={drawerTab!=='settings'}>

            <div className="admin-meta-grid">
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Status</span>
                <span className={`admin-pill ${user.is_active ? 'is-ok' : 'is-danger'}`}>
                  {user.is_active ? 'Active' : 'Suspended'}
                </span>
              </div>
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Verification</span>
                <span className={`admin-pill ${user.verified ? 'is-accent' : 'is-warn'}`}>
                  {user.verified ? 'Verified' : 'Unverified'}
                </span>
              </div>
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Auth Method</span>
                <span className="admin-mono">{user.registration_method}</span>
              </div>
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Active Sessions</span>
                <span className="admin-mono">{user.active_sessions}</span>
              </div>
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Registered</span>
                <span className="admin-mono">{user.created_at.slice(0, 10)}</span>
              </div>
              <div className="admin-meta-cell">
                <span className="admin-meta-label">Last Active</span>
                <span className="admin-mono">{user.last_active_at.slice(0, 16).replace('T', ' ')}</span>
              </div>
            </div>

            <div className="admin-section-card">
              <h3>Usage &amp; Estimated Cost</h3>
              <div className="admin-usage-split">
                {([
                  ['Today (UTC)', detail.today_usage],
                  ['This Month (UTC)', detail.month_usage],
                ] as const).map(([label, usage]) => (
                  <div key={label}>
                    <span className="admin-meta-label">{label}</span>
                    <strong className="admin-stat-val">{formatCompactNumber(usage.total_tokens)} tok</strong>
                    <span className="admin-sub-val">
                      {usage.calls > 0 && usage.unpriced_requests === usage.calls ? (
                        'Unpriced'
                      ) : (
                        <>
                          {currency !== 'vnd' && formatUsd(usage.cost_usd)}
                          {currency === 'both' && ' · '}
                          {currency !== 'usd' && formatVnd(usage.cost_vnd)}
                        </>
                      )}
                    </span>
                    {usage.unpriced_requests > 0 && (
                      <span className="admin-hint">{usage.unpriced_requests} unpriced · known cost only</span>
                    )}
                  </div>
                ))}
                <div>
                  <span className="admin-meta-label">Lifetime Requests</span>
                  <strong className="admin-stat-val">{user.request_count.toLocaleString()}</strong>
                  <span className="admin-sub-val">{user.failed_count} failed</span>
                </div>
              </div>
            </div>

            <div className="admin-section-card">
              <h3>Memorable Identity &amp; Search Handle</h3>
              <form className="admin-limits-form" onSubmit={(e) => void handleProfileSave(e)}>
                <div className="admin-limits-grid">
                  <label>
                    Display name
                    <input
                      type="text"
                      placeholder="e.g. Minh Nguyen"
                      value={fullNameDraft}
                      maxLength={120}
                      onChange={(e) => setFullNameDraft(e.target.value)}
                    />
                  </label>
                  <label>
                    Username (@handle)
                    <input
                      type="text"
                      placeholder="e.g. minh_nguyen"
                      value={usernameDraft}
                      maxLength={40}
                      onChange={(e) => setUsernameDraft(e.target.value)}
                    />
                  </label>
                </div>
                <div className="admin-limits-actions">
                  <button type="submit" className="btn btn-primary btn-sm" disabled={busyAction === 'profile'}>
                    {busyAction === 'profile' ? 'Saving…' : 'Save identity'}
                  </button>
                </div>
              </form>
            </div>

            <div className="admin-section-card">
              <h3>Account Controls &amp; Role</h3>
              <div className="admin-control-row">
                <div className="admin-control-field">
                  <label htmlFor="drawer-role">Role</label>
                  <div className="admin-inline-input">
                    <select
                      id="drawer-role"
                      value={roleValue}
                      disabled={viewerRole !== 'super_admin' || isSelf || busyAction === 'role'}
                      onChange={(e) => setRoleValue(e.target.value as UserRole)}
                    >
                      <option value="user">user</option>
                      <option value="admin">admin</option>
                      <option value="super_admin">super_admin</option>
                    </select>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={viewerRole !== 'super_admin' || isSelf || roleValue === user.role || busyAction === 'role'}
                      onClick={() => void handleRoleSave()}
                    >
                      <ShieldCheck size={14} aria-hidden="true" />
                      <span>{busyAction === 'role' ? 'Saving…' : 'Update role'}</span>
                    </button>
                  </div>
                  {viewerRole !== 'super_admin' && (
                    <span className="admin-hint">Only Super Admins can assign or revoke roles.</span>
                  )}
                </div>

                <div className="admin-control-field">
                  <label htmlFor="drawer-suspend-reason">Account Access</label>
                  <div className="admin-inline-input">
                    <input
                      id="drawer-suspend-reason"
                      type="text"
                      value={suspendReason}
                      placeholder={user.is_active ? 'Optional reason for audit log' : 'Reason for reactivation'}
                      disabled={isSelf || busyAction === 'status'}
                      onChange={(e) => setSuspendReason(e.target.value)}
                    />
                    {user.is_active ? (
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={isSelf || busyAction === 'status'}
                        onClick={() => void handleToggleStatus(false)}
                      >
                        {busyAction === 'status' ? 'Updating…' : 'Suspend user'}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={busyAction === 'status'}
                        onClick={() => void handleToggleStatus(true)}
                      >
                        {busyAction === 'status' ? 'Updating…' : 'Reactivate'}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            </div>

            <form className="admin-section-card" onSubmit={handleLimitsSave}>
              <h3>Per-User Usage Limits</h3>
              <p className="admin-hint">
                Leave blank to inherit workspace defaults. Token &amp; USD caps block AI turns with HTTP 429 when reached.
              </p>
              <div className="admin-limits-grid">
                <label>
                  <span>Daily token cap</span>
                  <input
                    type="number"
                    min={0}
                    placeholder="Inherited"
                    value={limitsDraft.daily_token_limit}
                    onChange={(e) => setLimitsDraft((p) => ({ ...p, daily_token_limit: e.target.value }))}
                  />
                </label>
                <label>
                  <span>Monthly token cap</span>
                  <input
                    type="number"
                    min={0}
                    placeholder="Inherited"
                    value={limitsDraft.monthly_token_limit}
                    onChange={(e) => setLimitsDraft((p) => ({ ...p, monthly_token_limit: e.target.value }))}
                  />
                </label>
                <label>
                  <span>Daily cost cap (USD)</span>
                  <input
                    type="number"
                    min={0}
                    step="0.01"
                    placeholder="Inherited"
                    value={limitsDraft.daily_cost_limit_usd}
                    onChange={(e) => setLimitsDraft((p) => ({ ...p, daily_cost_limit_usd: e.target.value }))}
                  />
                </label>
                <label>
                  <span>Monthly cost cap (USD)</span>
                  <input
                    type="number"
                    min={0}
                    step="0.01"
                    placeholder="Inherited"
                    value={limitsDraft.monthly_cost_limit_usd}
                    onChange={(e) => setLimitsDraft((p) => ({ ...p, monthly_cost_limit_usd: e.target.value }))}
                  />
                </label>
                <label>
                  <span>Daily agent turns (-1 unlimited)</span>
                  <input
                    type="number"
                    min={-1}
                    placeholder="Inherited"
                    value={limitsDraft.daily_agent_turns_limit}
                    onChange={(e) => setLimitsDraft((p) => ({ ...p, daily_agent_turns_limit: e.target.value }))}
                  />
                </label>
                <label>
                  <span>Daily paper indexes (-1 unlimited)</span>
                  <input
                    type="number"
                    min={-1}
                    placeholder="Inherited"
                    value={limitsDraft.daily_new_indexes_limit}
                    onChange={(e) => setLimitsDraft((p) => ({ ...p, daily_new_indexes_limit: e.target.value }))}
                  />
                </label>
                <label>
                  <span>Daily semantic retrievals (-1 unlimited)</span>
                  <input
                    type="number"
                    min={-1}
                    placeholder="Inherited"
                    value={limitsDraft.daily_semantic_retrievals_limit}
                    onChange={(e) => setLimitsDraft((p) => ({ ...p, daily_semantic_retrievals_limit: e.target.value }))}
                  />
                </label>
              </div>
              <div className="admin-form-actions">
                <button type="submit" className="btn btn-primary btn-sm" disabled={busyAction === 'limits'}>
                  {busyAction === 'limits' ? 'Saving limits…' : 'Save user limits'}
                </button>
              </div>
            </form>

            <div className="admin-section-card">
              <h3>Recent AI Requests ({detail.recent_requests.length})</h3>
              {detail.recent_requests.length === 0 ? (
                <p className="admin-hint">No AI requests logged for this user yet.</p>
              ) : (
                <div className="admin-table-scroll">
                  <table className="admin-table is-compact">
                    <thead>
                      <tr>
                        <th>Operation</th>
                        <th>Model</th>
                        <th>In / Out</th>
                        <th>Cost</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.recent_requests.slice(0, 15).map((r) => (
                        <tr key={r.id}>
                          <td className="admin-mono">{r.operation}</td>
                          <td className="admin-mono">{r.model}</td>
                          <td className="admin-mono">
                            {formatCompactNumber(r.input_tokens)} / {formatCompactNumber(r.output_tokens)}
                          </td>
                          <td className="admin-mono">
                            {r.cost_usd !== null ? formatUsd(r.cost_usd) : 'Unpriced'}
                          </td>
                          <td>
                            <span className={`admin-pill ${r.status.startsWith('success') ? 'is-ok' : 'is-danger'}`}>
                              {r.status}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
            </div>
          </div>
        ) : null}
      </aside>
    </div>
  );
};
