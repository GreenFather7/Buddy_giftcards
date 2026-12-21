// Проверка блока «Что делают в VPN» на странице проекта (static/vpnacts.js): итог словами и пусто без журнала.
// Запуск: node --test tests/vpnacts.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load() {
  const context = vm.createContext({ window: {}, document: {}, Intl, Math, JSON, String, Number });
  vm.runInContext(readFileSync(join(STATIC, 'vpnacts.js'), 'utf8'), context, { filename: 'vpnacts.js' });
  return context.window.BuddyVpnActs;
}

const kit = {
  int: (n) => new Intl.NumberFormat('ru-RU').format(n),
  plural: (n, one, few, many) => {
    const t = Math.abs(n) % 100, u = t % 10;
    if (t > 10 && t < 20) return many;
    return u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  },
};

test('итог периода словами: люди, действия, кто оплатил', () => {
  const V = load();
  assert.equal(V.summaryLine({ people: 12, actions: 41, paid: 3 }, kit), '12 человек · 41 действие · оплатили 3');
  assert.equal(V.summaryLine({ people: 1, actions: 2, paid: 0 }, kit), '1 человек · 2 действия');
});

test('без журнала действий блоков нет', () => {
  const V = load();
  assert.equal(V.blocks({ period: 'today' }, kit, new Date(), null).length, 0);
  assert.equal(V.blocks({ period: 'today', actions: null }, kit, new Date(), null).length, 0);
});
