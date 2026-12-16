// Проверка раздела «Возвраты» (static/winback.js): текст сообщения с подстановками и итог группы.
// Запуск: node --test tests/winback.test.mjs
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
  vm.runInContext(readFileSync(join(STATIC, 'winback.js'), 'utf8'), context, { filename: 'winback.js' });
  return context.window.BuddyWinback;
}

test('текст: подстановки бота отделены от обычного текста', () => {
  const parts = load().parts('Повторить — {звёзды} ⭐ до {дата}.');
  assert.deepEqual(JSON.parse(JSON.stringify(parts)), [
    { text: 'Повторить — ' }, { slot: 'звёзды', label: 'сколько брал' }, { text: ' ⭐ до ' },
    { slot: 'дата', label: 'дата конца' }, { text: '.' },
  ]);
});

test('итог: вернула рассылка, купили бы и так, вхолостую — и доли для полоски', () => {
  const v = load().verdict({ send: 100, bought: 30, control: 20, control_bought: 4, extra: 10, anyway: 20, idle: 70, extra_rub: 3000 });
  assert.equal(v.known, true);
  assert.equal(v.helped, true);
  assert.deepEqual([v.extra, v.anyway, v.idle], [10, 20, 70]);
  assert.deepEqual(Array.from(v.bar), [0.1, 0.2, 0.7]);
  assert.equal(plain(v.line), 'Писали 100 человек, купили 30%; кому не писали — 20%');
});

test('итог: рассылка не помогла — «вернула» ноль, все купившие — «купили бы и так»', () => {
  const v = load().verdict({ send: 50, bought: 5, control: 50, control_bought: 8, extra: -3, anyway: 5, idle: 45 });
  assert.equal(v.helped, false);
  assert.deepEqual([v.extra, v.anyway, v.idle], [0, 5, 45]);
});

test('итог без контроля: только «купили», сравнить не с чем', () => {
  const v = load().verdict({ send: 3, bought: 1, control: 0, control_bought: 0, extra: null, anyway: null, idle: 2 });
  assert.equal(v.known, false);
  assert.equal(v.anyway, 1);
  assert.equal(load().verdict({ send: 0, bought: 0, control: 4, control_bought: 1 }), null);
});

test('дата выбора: «16 дек.»', () => {
  assert.equal(plain(load().dayLabel('2026-12-16')), '16 дек.');
});
