// Проверка умных рассылок во вкладке «Возвраты» (static/campaign.js): подписи вариантов, лучший, сроки.
// Запуск: node --test tests/campaign.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');

function load() {
  const context = vm.createContext({ window: {}, document: {}, Intl, Math, JSON, String, Number });
  vm.runInContext(readFileSync(join(STATIC, 'campaign.js'), 'utf8'), context, { filename: 'campaign.js' });
  return context.window.BuddyCampaign;
}

test('вариант словами: сколько ушло, вернулось и доля людей сегодня', () => {
  const C = load();
  assert.equal(plain(C.variantLine({ status: 'active', sent: 1200, rate: 3.25, share: 0.62 })),
    'ушёл 1 200 людям, вернулись 3,3% · сегодня — 62% людей');
  assert.equal(C.variantLine({ status: 'active', sent: 0, rate: null, share: 0.5 }), 'ещё не уходил · сегодня — 50% людей');
  assert.equal(C.variantLine({ status: 'pending' }), 'Ждёт вашего «Одобрить»');
});

test('лучший — только когда есть с чем сравнить и отправок достаточно', () => {
  const C = load();
  const v = (id, sent, p) => ({ id, status: 'active', sent, p_best: p });
  assert.equal(C.leader([v(1, 500, 0.2), v(2, 400, 0.8)]), 2);
  assert.equal(C.leader([v(1, 500, 0.2), v(2, 40, 0.8)]), null);     // у второго мало отправок
  assert.equal(C.leader([v(1, 500, 1)]), null);
});

test('срок словами: против тех, кому не писали', () => {
  const C = load();
  assert.equal(C.armLine({ sent: 300, control: 60, rate: 8, control_rate: 2 }), 'вернулись 8% против 2% без сообщения');
  assert.equal(C.armLine({ sent: 0, control: 0 }), 'итога пока нет');
});

test('прогресс словами: на сколько процентов лучше с первых недель', () => {
  const C = load();
  assert.equal(C.progressChange({ start: 2, now: 3, delta: 1, change: 50 }).text, '▲ лучше на 50% с первых недель');
  assert.equal(C.progressChange({ start: 2, now: 1, delta: -1, change: -50 }).dir, 'down');
  assert.equal(plain(C.progressChange({ start: -1, now: 0.5, delta: 1.5, change: null }).text), '+1,5 на 100 сообщений с первых недель');
  assert.equal(C.progressChange({ now: 2, start: null, delta: null }), null);
});

test('шкала рассылок: отметка от «не помогает» до «отлично»', () => {
  const C = load();
  assert.equal(C.scalePos(-3), 0);              // хуже −1 на 100 — у левого края
  assert.equal(Math.round(C.scalePos(0)), 17);  // ноль — граница «не помогает» и «слабо»
  assert.equal(Math.round(C.scalePos(3)), 67);  // 3 на 100 — граница «хорошо» и «отлично»
  assert.equal(C.scalePos(9), 100);
});
