import type {
  ActiveHoldSummary,
  CreditLot,
  CreditTransaction,
  PlanSummary,
  PublicPlanSpec,
  RollingQuotaWindow,
  WalletSummary,
} from './credits-api.ts';

export const MICRORC = 1_000_000;
export const EXPIRING_SOON_WINDOW_SECONDS = 7 * 86400;

export type PlanStatusKind = 'ultimate' | 'pro' | 'max' | 'expired' | 'free';

export interface PlanPresentation {
  status: PlanStatusKind;
  isUltimate: boolean;
  isPro: boolean;
  isMax: boolean;
  isPaid: boolean;
  isExpired: boolean;
  badgeLabel: string;
  headline: string;
  expiresAt: number | null;
  autoRenew: boolean;
  paymentsEnabled: boolean;
  usdToVndRate: number | null;
  proPriceVnd: number | null;
  proDays: number | null;
  proCredits: number | null;
  maxPriceVnd: number | null;
  maxDays: number | null;
  maxCredits: number | null;
  plans: PublicPlanSpec[];
  serverMessage: string | null;
}

export type LotStateKind = 'expired' | 'used' | 'held' | 'active';

export interface PresentedLot {
  lotId: string;
  sourceType: string;
  sourceLabel: string;
  status: LotStateKind;
  statusLabel: string;
  grantedCredits: number;
  remainingCredits: number;
  availableCredits: number;
  reservedCredits: number;
  usedCredits: number;
  expiredCredits: number;
  expiresAt: number | null;
  createdAt: number;
  isExpiringSoon: boolean;
  campaignId: string | null;
  revenueVnd: number;
}

export interface WalletLotSummary {
  lots: PresentedLot[];
  activeCount: number;
  usedCount: number;
  expiredCount: number;
  usedCreditsTotal: number;
  expiredCreditsTotal: number;
  expiringSoonCredits: number;
  earliestExpiringAt: number | null;
  earliestExpiringCredits: number;
  heldLotsCount: number;
}

export type QuotaStateKind = 'idle' | 'active' | 'near_limit' | 'exhausted';
export type QuotaRecoveryMode = 'reopens_at' | 'held_only_limit' | 'partial_recovery' | 'unused';

export interface PresentedQuota {
  windowKey: '5h' | '7d';
  label: string;
  limit: number;
  used: number;
  held: number;
  remaining: number;
  usedPct: number;
  heldPct: number;
  totalPct: number;
  state: QuotaStateKind;
  recoveryMode: QuotaRecoveryMode;
  recoveryAt: number | null;
}

export interface PresentedHold {
  holdId: string;
  referenceShort: string;
  status: string;
  statusLabel: string;
  isUncertain: boolean;
  reservedCredits: number;
  reservedTokens: number | null;
  createdAt: number | null;
}

export interface HoldsSummary {
  items: PresentedHold[];
  uncertainCount: number;
  uncertainCredits: number;
  inFlightCount: number;
}

export type TransactionFilterKind = 'all' | 'grant' | 'usage' | 'hold';
export type TransactionStatusTone = 'ok' | 'warn' | 'neutral' | 'muted';

export interface PresentedTransaction {
  transactionId: string;
  createdAt: number;
  category: Exclude<TransactionFilterKind, 'all'>;
  typeLabel: string;
  credits: number;
  isPositive: boolean;
  isTemporaryHold: boolean;
  statusLabel: string;
  statusTone: TransactionStatusTone;
  sourceLabel: string | null;
  lotExpiresAt: number | null;
  lotExpired: boolean;
  revenueVnd: number;
  referenceShort: string | null;
}

export function formatCreditSourceLabel(sourceType: string | null | undefined, variant: 'lot' | 'txn' = 'lot'): string {
  switch (sourceType) {
    case 'welcome':
      return variant === 'txn' ? 'Welcome credit' : 'Welcome bonus';
    case 'promo':
      return 'Gift code';
    case 'pro':
      return variant === 'txn' ? 'Pro plan credit' : 'Research Pro';
    case 'max':
      return variant === 'txn' ? 'Max plan credit' : 'Research Max';
    case 'topup':
      return variant === 'txn' ? 'Top-up credit' : 'Manual top-up';
    case 'adjustment':
      return variant === 'txn' ? 'Manual adjustment' : 'Manual adjustment';
    default:
      return 'Credit grant';
  }
}

export function derivePlanPresentation(plan: PlanSummary | undefined, nowSeconds: number): PlanPresentation {
  const isUltimate = plan?.plan === 'ultimate' || plan?.unlimited === true;
  const expiresAt = typeof plan?.expires_at === 'number' && Number.isFinite(plan.expires_at) ? plan.expires_at : null;
  const activePaid = expiresAt === null || expiresAt > nowSeconds;
  const isPro = !isUltimate && plan?.plan === 'pro' && activePaid;
  const isMax = !isUltimate && plan?.plan === 'max' && activePaid;
  const isPaid = isUltimate || isPro || isMax;
  const isExpired = !isPaid && expiresAt !== null && expiresAt <= nowSeconds;
  const status: PlanStatusKind = isUltimate ? 'ultimate' : isMax ? 'max' : isPro ? 'pro' : isExpired ? 'expired' : 'free';

  return {
    status,
    isUltimate,
    isPro,
    isMax,
    isPaid,
    isExpired,
    badgeLabel: isUltimate ? 'Ultimate' : isMax ? 'Research Max' : isPro ? 'Research Pro' : isExpired ? 'Free · Pro expired' : 'Free Tier',
    headline: isUltimate ? 'Ultimate Plan' : isMax ? 'Research Max' : isPro ? 'Research Pro' : 'Free Tier',
    expiresAt,
    autoRenew: plan?.auto_renew === true,
    paymentsEnabled: plan?.payments_enabled === true,
    usdToVndRate: typeof plan?.usd_to_vnd_rate === 'number' && Number.isFinite(plan.usd_to_vnd_rate) ? plan.usd_to_vnd_rate : null,
    proPriceVnd: typeof plan?.pro_price_vnd === 'number' && Number.isFinite(plan.pro_price_vnd) ? plan.pro_price_vnd : null,
    proDays: typeof plan?.pro_days === 'number' && Number.isFinite(plan.pro_days) ? plan.pro_days : null,
    proCredits: typeof plan?.pro_credits === 'number' && Number.isFinite(plan.pro_credits) ? plan.pro_credits : null,
    maxPriceVnd: typeof plan?.max_price_vnd === 'number' && Number.isFinite(plan.max_price_vnd) ? plan.max_price_vnd : null,
    maxDays: typeof plan?.max_days === 'number' && Number.isFinite(plan.max_days) ? plan.max_days : null,
    maxCredits: typeof plan?.max_credits === 'number' && Number.isFinite(plan.max_credits) ? plan.max_credits : null,
    plans: Array.isArray(plan?.plans) ? plan.plans : [],
    serverMessage: typeof plan?.message === 'string' && plan.message.trim() ? plan.message.trim() : null,
  };
}

function lotCreditsValue(lot: CreditLot, microField: 'granted_microrc' | 'remaining_microrc' | 'reserved_microrc', creditField: 'granted_credits' | 'remaining_credits' | 'reserved_credits'): number {
  const micro = lot[microField];
  if (typeof micro === 'number' && Number.isFinite(micro)) return Math.max(0, micro) / MICRORC;
  const raw = lot[creditField];
  return typeof raw === 'number' && Number.isFinite(raw) ? Math.max(0, raw) : 0;
}

export function summarizeWalletLots(lots: readonly CreditLot[], nowSeconds: number): WalletLotSummary {
  const presented: PresentedLot[] = [];
  let activeCount = 0;
  let usedCount = 0;
  let expiredCount = 0;
  let usedMicroTotal = 0;
  let expiredMicroTotal = 0;
  let expiringSoonMicro = 0;
  let earliestExpiringAt: number | null = null;
  let earliestExpiringMicro = 0;
  let heldLotsCount = 0;

  for (const lot of lots) {
    const grantedMicro = typeof lot.granted_microrc === 'number' ? Math.max(0, lot.granted_microrc) : Math.round(lotCreditsValue(lot, 'granted_microrc', 'granted_credits') * MICRORC);
    const remainingMicro = typeof lot.remaining_microrc === 'number' ? Math.max(0, lot.remaining_microrc) : Math.round(lotCreditsValue(lot, 'remaining_microrc', 'remaining_credits') * MICRORC);
    const reservedMicro = typeof lot.reserved_microrc === 'number' ? Math.max(0, lot.reserved_microrc) : Math.round(lotCreditsValue(lot, 'reserved_microrc', 'reserved_credits') * MICRORC);

    const hasExpiry = lot.expires_at !== null && Number.isFinite(lot.expires_at);
    const isExpired = hasExpiry && (lot.expires_at as number) <= nowSeconds;
    const unheldRemainingMicro = Math.max(0, remainingMicro - reservedMicro);
    const usedMicro = Math.max(0, grantedMicro - remainingMicro);
    usedMicroTotal += usedMicro;

    if (reservedMicro > 0) heldLotsCount += 1;

    let status: LotStateKind;
    let statusLabel: string;
    if (isExpired) {
      status = 'expired';
      statusLabel = 'Expired';
      expiredCount += 1;
      expiredMicroTotal += unheldRemainingMicro;
    } else if (remainingMicro <= 0) {
      status = 'used';
      statusLabel = 'Used';
      usedCount += 1;
    } else if (reservedMicro > 0) {
      status = 'held';
      statusLabel = 'Active · Held';
      activeCount += 1;
    } else {
      status = 'active';
      statusLabel = 'Active';
      activeCount += 1;
    }

    const isExpiringSoon =
      !isExpired &&
      unheldRemainingMicro > 0 &&
      hasExpiry &&
      (lot.expires_at as number) - nowSeconds <= EXPIRING_SOON_WINDOW_SECONDS;

    if (isExpiringSoon && hasExpiry) {
      const exp = lot.expires_at as number;
      expiringSoonMicro += unheldRemainingMicro;
      if (earliestExpiringAt === null || exp < earliestExpiringAt) {
        earliestExpiringAt = exp;
        earliestExpiringMicro = unheldRemainingMicro;
      } else if (exp === earliestExpiringAt) {
        earliestExpiringMicro += unheldRemainingMicro;
      }
    }

    presented.push({
      lotId: lot.lot_id,
      sourceType: lot.source_type,
      sourceLabel: formatCreditSourceLabel(lot.source_type, 'lot'),
      status,
      statusLabel,
      grantedCredits: grantedMicro / MICRORC,
      remainingCredits: remainingMicro / MICRORC,
      availableCredits: isExpired ? 0 : unheldRemainingMicro / MICRORC,
      reservedCredits: reservedMicro / MICRORC,
      usedCredits: usedMicro / MICRORC,
      expiredCredits: isExpired ? unheldRemainingMicro / MICRORC : 0,
      expiresAt: hasExpiry ? (lot.expires_at as number) : null,
      createdAt: lot.created_at,
      isExpiringSoon,
      campaignId: lot.campaign_id ?? null,
      revenueVnd: lot.revenue_vnd ?? 0,
    });
  }

  return {
    lots: presented,
    activeCount,
    usedCount,
    expiredCount,
    usedCreditsTotal: usedMicroTotal / MICRORC,
    expiredCreditsTotal: expiredMicroTotal / MICRORC,
    expiringSoonCredits: expiringSoonMicro / MICRORC,
    earliestExpiringAt,
    earliestExpiringCredits: earliestExpiringMicro / MICRORC,
    heldLotsCount,
  };
}

export function presentQuotaWindow(
  windowKey: '5h' | '7d',
  windowData: RollingQuotaWindow | undefined,
): PresentedQuota {
  const label = windowKey === '5h' ? '5-Hour Rolling Quota' : '7-Day Rolling Quota';
  const unlimited = Boolean(windowData?.unlimited || (typeof windowData?.limit === 'number' && windowData.limit < 0));
  const limit = unlimited ? -1 : Math.max(0, Number(windowData?.limit ?? 0));
  const used = Math.max(0, Number(windowData?.used ?? 0));
  const held = Math.max(0, Number(windowData?.held ?? 0));
  const remaining = unlimited ? -1 : Math.max(0, Number(windowData?.remaining ?? Math.max(0, limit - used - held)));

  const usedPct = !unlimited && limit > 0 ? Math.min(100, (used / limit) * 100) : 0;
  const heldPct = !unlimited && limit > 0 ? Math.min(Math.max(0, 100 - usedPct), (held / limit) * 100) : 0;
  const totalPct = !unlimited && limit > 0 ? Math.min(100, Math.round(((used + held) / limit) * 100)) : 0;

  let state: QuotaStateKind = 'idle';
  if (!unlimited && limit > 0 && remaining === 0) {
    state = 'exhausted';
  } else if (!unlimited && limit > 0 && totalPct >= 80) {
    state = 'near_limit';
  } else if (used + held > 0) {
    state = 'active';
  }

  const resetAt = typeof windowData?.reset_at === 'number' && Number.isFinite(windowData.reset_at) ? windowData.reset_at : null;
  const nextRecoveryAt =
    typeof windowData?.next_recovery_at === 'number' && Number.isFinite(windowData.next_recovery_at)
      ? windowData.next_recovery_at
      : null;

  let recoveryMode: QuotaRecoveryMode;
  let recoveryAt: number | null;
  if (!unlimited && remaining === 0 && limit > 0) {
    if (resetAt !== null) {
      recoveryMode = 'reopens_at';
      recoveryAt = resetAt;
    } else {
      recoveryMode = 'held_only_limit';
      recoveryAt = nextRecoveryAt;
    }
  } else if (nextRecoveryAt !== null) {
    recoveryMode = 'partial_recovery';
    recoveryAt = nextRecoveryAt;
  } else {
    recoveryMode = 'unused';
    recoveryAt = null;
  }

  return {
    windowKey,
    label,
    limit,
    used,
    held,
    remaining,
    usedPct,
    heldPct,
    totalPct,
    state,
    recoveryMode,
    recoveryAt,
  };
}

export function presentActiveHolds(holds: readonly ActiveHoldSummary[] | undefined): HoldsSummary {
  const items: PresentedHold[] = [];
  let uncertainCount = 0;
  let uncertainCredits = 0;
  let inFlightCount = 0;

  for (const hold of holds ?? []) {
    const status = hold.status || 'reserved';
    const isUncertain = status === 'uncertain';
    const reservedCredits =
      typeof hold.reserved_credits === 'number' && Number.isFinite(hold.reserved_credits)
        ? Math.max(0, hold.reserved_credits)
        : typeof hold.reserved_microrc === 'number' && Number.isFinite(hold.reserved_microrc)
          ? Math.max(0, hold.reserved_microrc) / MICRORC
          : 0;

    if (isUncertain) {
      uncertainCount += 1;
      uncertainCredits += reservedCredits;
    } else {
      inFlightCount += 1;
    }

    const statusLabel =
      status === 'uncertain'
        ? 'Pending verification'
        : status === 'dispatched'
          ? 'In progress'
          : status === 'reserved'
            ? 'Reserved'
            : 'Pending';

    items.push({
      holdId: hold.hold_id,
      referenceShort: hold.hold_id ? hold.hold_id.slice(0, 12) : 'hold',
      status,
      statusLabel,
      isUncertain,
      reservedCredits,
      reservedTokens: typeof hold.reserved_tokens === 'number' && Number.isFinite(hold.reserved_tokens) ? hold.reserved_tokens : null,
      createdAt: typeof hold.created_at === 'number' && Number.isFinite(hold.created_at) ? hold.created_at : null,
    });
  }

  return { items, uncertainCount, uncertainCredits, inFlightCount };
}

export function presentTransactions(
  transactions: readonly CreditTransaction[],
  lots: readonly CreditLot[],
  holds: readonly ActiveHoldSummary[] | undefined,
  nowSeconds: number,
): PresentedTransaction[] {
  const lotsById = new Map<string, CreditLot>();
  for (const lot of lots) lotsById.set(lot.lot_id, lot);

  const holdsById = new Map<string, ActiveHoldSummary>();
  for (const hold of holds ?? []) holdsById.set(hold.hold_id, hold);

  return transactions.map((txn) => {
    const linkedLot = txn.lot_id ? lotsById.get(txn.lot_id) : undefined;
    const linkedHold = txn.hold_id ? holdsById.get(txn.hold_id) : undefined;
    const lotExpired = Boolean(linkedLot && linkedLot.expires_at !== null && linkedLot.expires_at <= nowSeconds);
    const sourceLabel = linkedLot ? formatCreditSourceLabel(linkedLot.source_type, 'txn') : null;

    let category: Exclude<TransactionFilterKind, 'all'> = 'usage';
    let typeLabel = 'Credit activity';
    let statusLabel = 'Recorded';
    let statusTone: TransactionStatusTone = 'neutral';

    if (txn.kind === 'grant') {
      category = 'grant';
      typeLabel = sourceLabel ?? 'Credit grant';
      if (lotExpired) {
        statusLabel = 'Credited · Lot expired';
        statusTone = 'muted';
      } else {
        statusLabel = 'Credited';
        statusTone = 'ok';
      }
    } else if (txn.kind === 'debit') {
      category = 'usage';
      typeLabel = 'Research usage';
      statusLabel = 'Used';
      statusTone = 'neutral';
    } else if (txn.kind === 'hold') {
      category = 'hold';
      typeLabel = 'Temporary hold';
      if (linkedHold?.status === 'uncertain') {
        statusLabel = 'Pending verification';
        statusTone = 'warn';
      } else if (linkedHold) {
        statusLabel = 'Active hold';
        statusTone = 'warn';
      } else {
        statusLabel = 'Settled or released';
        statusTone = 'muted';
      }
    } else if (txn.kind === 'release') {
      category = 'hold';
      typeLabel = 'Hold released';
      statusLabel = 'Returned';
      statusTone = 'ok';
    } else if (txn.kind === 'adjustment' || txn.kind === 'refund' || txn.kind === 'revocation') {
      category = 'grant';
      typeLabel =
        txn.kind === 'refund'
          ? 'Payment refund'
          : txn.kind === 'revocation'
            ? 'Credit revocation'
            : 'Manual adjustment';
      statusLabel = (txn.credits ?? txn.amount_microrc) >= 0 ? 'Added' : 'Adjusted';
      statusTone = (txn.credits ?? txn.amount_microrc) >= 0 ? 'ok' : 'warn';
    } else if (txn.kind) {
      typeLabel = txn.kind.charAt(0).toUpperCase() + txn.kind.slice(1);
    }

    const credits =
      typeof txn.credits === 'number' && Number.isFinite(txn.credits)
        ? txn.credits
        : (txn.amount_microrc ?? 0) / MICRORC;

    const rawRef = txn.lot_id || txn.hold_id || txn.transaction_id;

    return {
      transactionId: txn.transaction_id,
      createdAt: txn.created_at,
      category,
      typeLabel,
      credits,
      isPositive: credits >= 0,
      isTemporaryHold: txn.kind === 'hold',
      statusLabel,
      statusTone,
      sourceLabel,
      lotExpiresAt: linkedLot?.expires_at ?? null,
      lotExpired,
      revenueVnd: txn.revenue_vnd ?? 0,
      referenceShort: rawRef ? rawRef.slice(0, 12) : null,
    };
  });
}

export function normalizeAndValidatePromoCode(raw: string): { valid: boolean; code: string; error: string | null } {
  const code = raw.trim().toUpperCase();
  if (!code) {
    return { valid: false, code: '', error: 'Enter a gift or promo code.' };
  }
  if (!/^[A-Z0-9_-]{1,64}$/.test(code)) {
    return {
      valid: false,
      code,
      error: 'Codes can only contain letters, numbers, hyphens (-), and underscores (_).',
    };
  }
  return { valid: true, code, error: null };
}

export function buildUsageSnapshot(wallet: WalletSummary, nowSeconds: number) {
  const plan = derivePlanPresentation(wallet.plan, nowSeconds);
  const lotSummary = summarizeWalletLots(wallet.lots ?? [], nowSeconds);
  const holdsSummary = presentActiveHolds(wallet.holds);
  const quota5h = presentQuotaWindow('5h', wallet.quotas?.['5h']);
  const quota7d = presentQuotaWindow('7d', wallet.quotas?.['7d']);
  const transactions = presentTransactions(wallet.transactions ?? [], wallet.lots ?? [], wallet.holds, nowSeconds);

  return {
    plan,
    lotSummary,
    holdsSummary,
    quota5h,
    quota7d,
    transactions,
    creditsExhausted: plan.isUltimate || wallet.is_unlimited ? false : wallet.available_credits <= 0,
    hasHeldCredits: wallet.held_credits > 0,
  };
}
