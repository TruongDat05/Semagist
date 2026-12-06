import type { I18nKey } from './i18n';
import type { buildUsageSnapshot } from './usage-presentation';

const LABEL_KEYS = {
  'Welcome credit': 'usage.srcWelcome', 'Welcome bonus': 'usage.srcWelcome',
  'Gift code': 'usage.srcPromo', 'Pro plan credit': 'usage.srcProCredit',
  'Max plan credit': 'usage.srcMaxCredit', 'Top-up credit': 'usage.srcTopup',
  'Manual top-up': 'usage.srcTopup', 'Manual adjustment': 'usage.srcAdjustment',
  'Credit grant': 'usage.txnGrant', 'Research usage': 'usage.txnUsage',
  'Temporary hold': 'usage.txnHold', 'Hold released': 'usage.txnRelease',
  'Payment refund': 'usage.txnRefund', 'Credit revocation': 'usage.txnRevocation',
  'Credited': 'usage.txnCredited', 'Credited · Lot expired': 'usage.txnCreditedExpired',
  'Used': 'usage.txnUsed', 'Pending verification': 'usage.txnPending',
  'Active hold': 'usage.txnActiveHold', 'Settled or released': 'usage.txnSettled',
  'Returned': 'usage.txnReturned', 'Added': 'usage.txnAdded', 'Adjusted': 'usage.txnAdjusted',
  'Recorded': 'usage.recorded', 'Expired': 'usage.lotExpired',
  'Active · Held': 'usage.lotHeld', 'Active': 'usage.lotActive',
  'Free Tier': 'pricing.free', 'Free · Pro expired': 'usage.freeExpired',
} satisfies Record<string, I18nKey>;

/** Localize display labels without changing the wallet's accounting or status calculations. */
export function localizeUsageSnapshot(
  snapshot: ReturnType<typeof buildUsageSnapshot>,
  translate: (key: I18nKey) => string,
): ReturnType<typeof buildUsageSnapshot> {
  const label = (value: string) => {
    const key = LABEL_KEYS[value as keyof typeof LABEL_KEYS];
    return key ? translate(key) : value;
  };
  return {
    ...snapshot,
    plan: { ...snapshot.plan, badgeLabel: label(snapshot.plan.badgeLabel), headline: label(snapshot.plan.headline) },
    lotSummary: { ...snapshot.lotSummary, lots: snapshot.lotSummary.lots.map(lot => ({
      ...lot, sourceLabel: label(lot.sourceLabel), statusLabel: label(lot.statusLabel),
    })) },
    transactions: snapshot.transactions.map(tx => ({
      ...tx, typeLabel: label(tx.typeLabel), statusLabel: label(tx.statusLabel),
    })),
  };
}
