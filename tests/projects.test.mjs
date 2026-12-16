// Проверка вкладки «Проекты» (static/projects.js): суммы по валютам, сравнение со вчера и время оплат.
// Запуск: node --test tests/projects.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');

function load() {
  const context = vm.createContext({ window: {}, document: {}, Intl, Date, Number, Math, JSON, String, Array, Object });
  vm.runInContext(readFileSync(join(STATIC, 'projects.js'), 'utf8'), context, { filename: 'projects.js' });
  return context.window.BuddyProjects;
}

test('суммы: главная валюта первой, нули не показываем', () => {
  const P = load();
  assert.equal(plain(P.amountsText({ XTR: 90, RUB: 1639 }, 'RUB')), '1 639 ₽ + 90 ⭐');
  assert.equal(plain(P.amountsText({ VPN_UNITS: 200 }, 'VPN_UNITS')), '200 ⭐');
  assert.equal(plain(P.amountsText({}, 'RUB')), '0 ₽');
});

test('сравнение со вчера к этому времени', () => {
  const P = load();
  assert.equal(P.change(150, 100).text, '▲ +50% к вчера в это время');
  assert.equal(P.change(50, 100).dir, 'down');
  assert.equal(P.change(0, 0), null);
});

test('время оплаты по Москве: сегодня, вчера, раньше', () => {
  const P = load();
  const now = new Date('2026-12-16T09:00:00Z');
  assert.equal(P.when('2026-12-16 08:14:32', now), '11:14');
  assert.equal(P.when('2026-12-15 18:30:00', now), 'вчера 21:30');
  assert.equal(plain(P.when('2026-12-14 06:00:00', now)), '14 дек. 09:00');
});

test('сводка VPN: база и истекающие платные', () => {
  const s = load().summary({
    product: 'vpn', today: { payments: 2, payers: 2, first: 0, amounts: { VPN_UNITS: 200 } },
    yesterday_same: { payments: 1, payers: 1, first: 0, amounts: { VPN_UNITS: 100 } },
    daily: [{ day: '2026-12-16', registrations: 28, payments: 2, amounts: { VPN_UNITS: 200 } }],
    overview: { users: 76567, unexpired_paid_or_granted: 627, unexpired_trials: 210 },
    subscriptions: [{ tariff: 'basic', trial: false, expiring_7d: 134 }, { tariff: 'basic', trial: true, expiring_7d: 50 }],
  });
  assert.equal(s.main, 'VPN_UNITS');
  assert.equal(s.delta.dir, 'up');
  assert.deepEqual(JSON.parse(JSON.stringify(s.base)), [['Пользователей', 76567], ['Действует платных', 627],
    ['Пробных сейчас', 210], ['Платных истекает за неделю', 134]]);
  assert.equal(s.tiles[3][1], 28);
});
