import { useEffect, useState } from 'react';
import { useI18n } from '../i18n';

export function CatalogLoading({ message, onCancel }: { message: string | null; onCancel: () => void }) {
  const { t } = useI18n();
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const start = performance.now();
    const timer = window.setInterval(() => setSeconds(Math.floor((performance.now() - start) / 1000)), 1000);
    return () => clearInterval(timer);
  }, []);
  return <div className="loading-banner">
    <div className="spinner-ring spinner-ring-sm" aria-hidden="true" />
    <div className="catalog-loading-copy">
      <span role="status" aria-live="polite">{message || t('catalog.loadingDefault')}</span>
      <small>{t('catalog.loadingSub', { seconds })}{seconds >= 15 ? t('catalog.loadingCanCancel') : ''}</small>
    </div>
    <button type="button" className="text-btn" onClick={onCancel}>{t('catalog.cancel')}</button>
  </div>;
}
