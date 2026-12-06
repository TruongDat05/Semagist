import assert from 'node:assert/strict';
import test from 'node:test';
import { EXTENDED_EN, EXTENDED_VI, EXTENDED_FR, EXTENDED_DE, EXTENDED_ZH, EXTENDED_ES } from '../src/i18n-extended.ts';
import { buildUsageSnapshot } from '../src/usage-presentation.ts';
import { localizeUsageSnapshot } from '../src/usage-labels.ts';

const dictionaries = { en: EXTENDED_EN, vi: EXTENDED_VI, fr: EXTENDED_FR, de: EXTENDED_DE, zh: EXTENDED_ZH, es: EXTENDED_ES };
test('account and usage translations cover six locales with matching interpolation fields', () => {
  for (const [locale, dict] of Object.entries(dictionaries)) {
    for (const [key, value] of Object.entries(EXTENDED_EN)) {
      if (!/^(settings\.|account\.|usage\.|arxivOps\.|pricing\.notebooks)/.test(key)) continue;
      assert.ok(dict[key]?.trim(), `${locale}: missing ${key}`);
      const fields = s => [...s.matchAll(/\{(\w+)\}/g)].map(m => m[1]).sort();
      assert.deepEqual(fields(dict[key]), fields(value), `${locale}: ${key}`);
    }
  }
  assert.equal(EXTENDED_VI['settings.changePassword'], 'Đổi mật khẩu');
  assert.equal(EXTENDED_VI['usage.quotaRecovery'], 'Hạn mức được khôi phục {time}');
});
test('localized wallet labels preserve all balances, quotas, statuses and source records', () => {
  const lot = { lot_id:'welcome', source_type:'welcome', granted_credits:500, remaining_credits:420, reserved_credits:0,
    expires_at:null, created_at:1, owner_id:'fixture' };
  const wallet = { balance_credits:420,available_credits:420,held_credits:0,rc_per_service_usd:1000,
    plan:{plan:'free',expires_at:null},quotas:{'5h':{limit:200000,used:10000,held:0,remaining:190000},'7d':{limit:1000000,used:10000,held:0,remaining:990000}},
    lots:[lot], transactions:[{transaction_id:'grant',kind:'grant',lot_id:'welcome',credits:500,amount_microrc:500000000,created_at:1}],holds:[] };
  const snapshot = buildUsageSnapshot(wallet,1000);
  const before = structuredClone(snapshot);
  const local = localizeUsageSnapshot(snapshot,key=>EXTENDED_VI[key]??key);
  assert.equal(local.lotSummary.lots[0].sourceLabel,'Quà chào mừng');
  assert.equal(local.lotSummary.lots[0].statusLabel,EXTENDED_VI['usage.lotActive']);
  assert.equal(local.transactions[0].typeLabel,EXTENDED_VI['usage.srcWelcome']);
  const stripLabels = value => Array.isArray(value) ? value.map(stripLabels) : value && typeof value==='object'
    ? Object.fromEntries(Object.entries(value).filter(([key])=>!['sourceLabel','statusLabel','typeLabel','badgeLabel','headline'].includes(key)).map(([key,value])=>[key,stripLabels(value)])) : value;
  assert.deepEqual(stripLabels(local),stripLabels(snapshot));
  assert.deepEqual(snapshot,before);
});
