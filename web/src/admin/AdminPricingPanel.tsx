import React, { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Info, RefreshCw, ShieldAlert } from 'lucide-react';
import {
  AdminApiError,
  createAdminPricingSnapshot,
  fetchAdminPricing,
  syncAdminPricing,
  updateAdminBudget,
  type LiveModelRate,
  type PricingCatalogResponse,
} from './admin-api.ts';
import { formatVnd, type CurrencyView } from './AdminCharts.tsx';

interface AdminPricingPanelProps {
  token: string;
  currency: CurrencyView;
  onUpdated: () => void;
}

export const AdminPricingPanel: React.FC<AdminPricingPanelProps> = ({
  token,
  currency,
  onUpdated,
}) => {
  const [catalog, setCatalog] = useState<PricingCatalogResponse | null>(null);
  const [liveRates, setLiveRates] = useState<LiveModelRate[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [staleAt, setStaleAt] = useState<string | null>(null);

  const [budgetForm, setBudgetForm] = useState({
    usd_to_vnd_rate: '25400',
    daily_budget_usd: '',
    monthly_budget_usd: '',
    alert_threshold_pct: '80',
    enforce_hard_cap: true,
  });

  const [snapForm, setSnapForm] = useState({
    provider: 'default',
    model: '',
    input_usd_per_1m: '0.45',
    output_usd_per_1m: '3.20',
    cached_input_usd_per_1m: '0.05',
    notes: 'Manual snapshot update',
  });

  const loadCatalog = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchAdminPricing(token, signal);
      if (signal?.aborted) return;
      setCatalog(res);
      setStaleAt(null);
      setBudgetForm({
        usd_to_vnd_rate: String(res.billing.usd_to_vnd_rate),
        daily_budget_usd: res.billing.daily_budget_usd !== null ? String(res.billing.daily_budget_usd) : '',
        monthly_budget_usd: res.billing.monthly_budget_usd !== null ? String(res.billing.monthly_budget_usd) : '',
        alert_threshold_pct: String(res.billing.alert_threshold_pct),
        enforce_hard_cap: res.billing.enforce_hard_cap,
      });
    } catch (err) {
      if (signal?.aborted) return;
      setError(err instanceof AdminApiError ? err.detail : 'Unable to load pricing configuration.');
      setStaleAt((prev) => prev ?? new Date().toISOString().slice(11, 19) + ' UTC');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    const controller = new AbortController();
    void loadCatalog(controller.signal);
    return () => controller.abort();
  }, [loadCatalog]);

  const handleSaveBudget = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy('budget');
    setError(null);
    setNotice(null);
    try {
      await updateAdminBudget(token, {
        usd_to_vnd_rate: Number(budgetForm.usd_to_vnd_rate) || 25400,
        daily_budget_usd: budgetForm.daily_budget_usd.trim() ? Number(budgetForm.daily_budget_usd) : null,
        monthly_budget_usd: budgetForm.monthly_budget_usd.trim() ? Number(budgetForm.monthly_budget_usd) : null,
        alert_threshold_pct: Number(budgetForm.alert_threshold_pct) || 80,
        enforce_hard_cap: budgetForm.enforce_hard_cap,
      });
      setNotice('Global billing settings and VND exchange rate updated.');
      await loadCatalog();
      onUpdated();
    } catch (err) {
      setError(err instanceof AdminApiError ? err.detail : 'Unable to save budget settings.');
    } finally {
      setBusy(null);
    }
  };

  const handleCreateSnapshot = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy('snapshot');
    setError(null);
    setNotice(null);
    try {
      const res = await createAdminPricingSnapshot(token, {
        provider: snapForm.provider.trim(),
        model: snapForm.model.trim(),
        input_usd_per_1m: Number(snapForm.input_usd_per_1m),
        output_usd_per_1m: Number(snapForm.output_usd_per_1m),
        cached_input_usd_per_1m: snapForm.cached_input_usd_per_1m.trim()
          ? Number(snapForm.cached_input_usd_per_1m)
          : null,
        pricing_source: 'admin_override',
        notes: snapForm.notes.trim(),
      });
      setCatalog(res.catalog);
      setNotice(`Created immutable pricing snapshot for ${res.snapshot.model}. Historical records retain previous rates.`);
      onUpdated();
    } catch (err) {
      setError(err instanceof AdminApiError ? err.detail : 'Unable to create pricing snapshot.');
    } finally {
      setBusy(null);
    }
  };

  const handleSyncLivePricing = async (apply: boolean) => {
    setBusy(apply ? 'sync-apply' : 'sync-preview');
    setError(null);
    setNotice(null);
    try {
      const res = await syncAdminPricing(token, apply);
      setLiveRates(res.live_models);
      setCatalog(res.catalog);
      setNotice(
        apply
          ? `Verified live provider /v1/models rates (${res.updated_models.length} snapshots updated).`
          : `Fetched ${res.live_models.length} official model rates from provider /v1/models.`,
      );
      if (apply) onUpdated();
    } catch (err) {
      setError(err instanceof AdminApiError ? err.detail : 'Unable to query provider /v1/models.');
    } finally {
      setBusy(null);
    }
  };

  const rate = catalog?.billing.usd_to_vnd_rate ?? 25400;

  return (
    <div className="admin-panel-stack" aria-busy={loading}>
      <div className="admin-banner is-info">
        <Info size={16} aria-hidden="true" />
        <span>
          <strong>Estimated snapshot pricing vs. provider billing:</strong> Token costs are computed server-side using immutable pricing snapshots in effect at request time (including discounted cached input rates where reported). They are estimates and may differ from actual provider invoices.
        </span>
      </div>

      {error && (
        <div className="admin-banner is-danger" role="alert">
          <ShieldAlert size={16} aria-hidden="true" />
          <div className="admin-banner-copy">
            <span>{error}</span>
            {catalog && staleAt && (
              <span className="admin-hint">Showing previously loaded tariff catalog (stale since {staleAt}).</span>
            )}
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadCatalog()}>
            Retry
          </button>
        </div>
      )}
      {notice && (
        <div className="admin-banner is-success" role="status">
          <CheckCircle2 size={16} aria-hidden="true" />
          <span>{notice}</span>
        </div>
      )}

      <div className="admin-two-col">
        <form className="admin-card" onSubmit={handleSaveBudget}>
          <div className="admin-card-head">
            <div>
              <h3>Global Budget &amp; Currency</h3>
              <p>Control USD/VND rate, spending alerts, and automatic hard caps.</p>
            </div>
          </div>

          <div className="admin-limits-grid">
            <label>
              <span>USD → VND exchange rate</span>
              <input
                type="number"
                step="1"
                min="1"
                value={budgetForm.usd_to_vnd_rate}
                onChange={(e) => setBudgetForm((p) => ({ ...p, usd_to_vnd_rate: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Alert threshold (%)</span>
              <input
                type="number"
                min="1"
                max="100"
                step="1"
                value={budgetForm.alert_threshold_pct}
                onChange={(e) => setBudgetForm((p) => ({ ...p, alert_threshold_pct: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Daily global budget (USD)</span>
              <input
                type="number"
                min="0"
                step="0.01"
                placeholder="No cap"
                value={budgetForm.daily_budget_usd}
                onChange={(e) => setBudgetForm((p) => ({ ...p, daily_budget_usd: e.target.value }))}
              />
            </label>
            <label>
              <span>Monthly global budget (USD)</span>
              <input
                type="number"
                min="0"
                step="0.01"
                placeholder="No cap"
                value={budgetForm.monthly_budget_usd}
                onChange={(e) => setBudgetForm((p) => ({ ...p, monthly_budget_usd: e.target.value }))}
              />
            </label>
          </div>

          <label className="admin-checkbox-row">
            <input
              type="checkbox"
              checked={budgetForm.enforce_hard_cap}
              onChange={(e) => setBudgetForm((p) => ({ ...p, enforce_hard_cap: e.target.checked }))}
            />
            <span>Enforce hard cap (block AI execution with HTTP 429 when global budget is reached)</span>
          </label>

          <div className="admin-form-actions">
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
              {busy === 'budget' ? 'Saving…' : 'Save budget settings'}
            </button>
          </div>
        </form>

        <form className="admin-card" onSubmit={handleCreateSnapshot}>
          <div className="admin-card-head">
            <div>
              <h3>Update Model Pricing Snapshot</h3>
              <p>Creates a new snapshot without rewriting historical request costs.</p>
            </div>
          </div>

          <div className="admin-limits-grid">
            <label>
              <span>Provider</span>
              <input
                type="text"
                value={snapForm.provider}
                onChange={(e) => setSnapForm((p) => ({ ...p, provider: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Model identifier</span>
              <input
                type="text"
                placeholder="e.g. chat-model"
                value={snapForm.model}
                onChange={(e) => setSnapForm((p) => ({ ...p, model: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Input ($ / 1M tokens)</span>
              <input
                type="number"
                min="0"
                step="0.0001"
                value={snapForm.input_usd_per_1m}
                onChange={(e) => setSnapForm((p) => ({ ...p, input_usd_per_1m: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Output ($ / 1M tokens)</span>
              <input
                type="number"
                min="0"
                step="0.0001"
                value={snapForm.output_usd_per_1m}
                onChange={(e) => setSnapForm((p) => ({ ...p, output_usd_per_1m: e.target.value }))}
                required
              />
            </label>
            <label>
              <span>Cached input ($ / 1M, optional)</span>
              <input
                type="number"
                min="0"
                step="0.0001"
                placeholder="Standard input rate"
                value={snapForm.cached_input_usd_per_1m}
                onChange={(e) => setSnapForm((p) => ({ ...p, cached_input_usd_per_1m: e.target.value }))}
              />
            </label>
            <label>
              <span>Change note</span>
              <input
                type="text"
                value={snapForm.notes}
                onChange={(e) => setSnapForm((p) => ({ ...p, notes: e.target.value }))}
              />
            </label>
          </div>

          <div className="admin-form-actions">
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy !== null}>
              {busy === 'snapshot' ? 'Creating snapshot…' : 'Publish new snapshot'}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={busy !== null}
              onClick={() => void handleSyncLivePricing(false)}
            >
              <RefreshCw size={14} aria-hidden="true" />
              <span>{busy === 'sync-preview' ? 'Checking rates…' : 'Check live rates'}</span>
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={busy !== null}
              onClick={() => void handleSyncLivePricing(true)}
            >
              <span>{busy === 'sync-apply' ? 'Syncing…' : 'Sync & apply live rates'}</span>
            </button>
          </div>
        </form>
      </div>

      {liveRates && (
        <div className="admin-card">
          <div className="admin-card-head">
            <div>
              <h3>Live /v1/models Rate Verification</h3>
              <p>Directly retrieved from {liveRates.length} provider endpoints.</p>
            </div>
          </div>
          <div className="admin-table-scroll">
            <table className="admin-table is-compact">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Context</th>
                  <th>Input / 1M (USD)</th>
                  <th>Output / 1M (USD)</th>
                  <th>Input / 1M (VND)</th>
                </tr>
              </thead>
              <tbody>
                {liveRates.map((m) => (
                  <tr key={m.model}>
                    <td className="admin-mono">{m.model}</td>
                    <td className="admin-mono">{m.context_length?.toLocaleString() ?? '—'}</td>
                    <td className="admin-mono">${m.input_usd_per_1m.toFixed(4)}</td>
                    <td className="admin-mono">${m.output_usd_per_1m.toFixed(4)}</td>
                    <td className="admin-mono">{formatVnd(m.input_usd_per_1m * rate)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Active Model Tariffs ({catalog?.active.length ?? 0})</h3>
            <p>Exchange rate: 1 USD = {rate.toLocaleString()} VND · Click a model name to load it into the snapshot editor.</p>
          </div>
        </div>
        {loading && !catalog ? (
          <p className="admin-hint" role="status">Loading active pricing catalog…</p>
        ) : (catalog?.active.length ?? 0) === 0 ? (
          <p className="admin-hint">No active pricing snapshots configured.</p>
        ) : (
          <div className="admin-table-scroll">
            <table className="admin-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Provider</th>
                  <th>Input / 1M</th>
                  <th>Cached In / 1M</th>
                  <th>Output / 1M</th>
                  <th>Source</th>
                  <th>Effective From</th>
                </tr>
              </thead>
              <tbody>
                {(catalog?.active ?? []).map((snap) => (
                  <tr key={snap.snapshot_id}>
                    <td>
                      <button
                        type="button"
                        className="admin-link-btn admin-mono"
                        onClick={() =>
                          setSnapForm({
                            provider: snap.provider,
                            model: snap.model,
                            input_usd_per_1m: String(snap.input_usd_per_1m),
                            output_usd_per_1m: String(snap.output_usd_per_1m),
                            cached_input_usd_per_1m:
                              snap.cached_input_usd_per_1m !== null ? String(snap.cached_input_usd_per_1m) : '',
                            notes: `Updated tariff for ${snap.model}`,
                          })
                        }
                      >
                        {snap.model}
                      </button>
                    </td>
                    <td className="admin-mono">{snap.provider}</td>
                    <td className="admin-mono">
                      {currency !== 'vnd' && `$${snap.input_usd_per_1m.toFixed(4)}`}
                      {currency === 'both' && ' · '}
                      {currency !== 'usd' && formatVnd(snap.input_usd_per_1m * rate)}
                    </td>
                    <td className="admin-mono">
                      {snap.cached_input_usd_per_1m !== null ? `$${snap.cached_input_usd_per_1m.toFixed(4)}` : 'Standard'}
                    </td>
                    <td className="admin-mono">
                      {currency !== 'vnd' && `$${snap.output_usd_per_1m.toFixed(4)}`}
                      {currency === 'both' && ' · '}
                      {currency !== 'usd' && formatVnd(snap.output_usd_per_1m * rate)}
                    </td>
                    <td><span className="admin-pill">{snap.pricing_source}</span></td>
                    <td className="admin-mono">{snap.effective_from.slice(0, 16).replace('T', ' ')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="admin-card">
        <div className="admin-card-head">
          <div>
            <h3>Historical Pricing Snapshots ({catalog?.history.length ?? 0})</h3>
            <p>Audit trail of past tariffs preserving point-in-time request costs.</p>
          </div>
        </div>
        {(catalog?.history.length ?? 0) === 0 ? (
          <p className="admin-hint">No historical pricing snapshots recorded yet.</p>
        ) : (
          <div className="admin-table-scroll">
            <table className="admin-table is-compact">
              <thead>
                <tr>
                  <th>Status</th>
                  <th>Model</th>
                  <th>Input / Out ($/1M)</th>
                  <th>Cached ($/1M)</th>
                  <th>Author</th>
                  <th>Effective Window</th>
                </tr>
              </thead>
              <tbody>
                {(catalog?.history ?? []).map((snap) => (
                  <tr key={snap.snapshot_id}>
                    <td>
                      <span className={`admin-pill ${snap.is_active ? 'is-ok' : ''}`}>
                        {snap.is_active ? 'Active' : 'Retired'}
                      </span>
                    </td>
                    <td className="admin-mono">{snap.model}</td>
                    <td className="admin-mono">
                      ${snap.input_usd_per_1m.toFixed(4)} / ${snap.output_usd_per_1m.toFixed(4)}
                    </td>
                    <td className="admin-mono">
                      {snap.cached_input_usd_per_1m !== null ? `$${snap.cached_input_usd_per_1m.toFixed(4)}` : '—'}
                    </td>
                    <td className="admin-mono">{snap.created_by}</td>
                    <td className="admin-mono">
                      {snap.effective_from.slice(0, 10)} → {snap.effective_to ? snap.effective_to.slice(0, 10) : 'Present'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
