// Проверка карточки разового письма (static/oneoff.js): сроки, ход отправки, итог словами.
// Запуск: node --test tests/oneoff.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');

function load() {
  const context = vm.createContext({ window: {}, document: {}, Intl, Math, String, Number });
  vm.runInContext(readFileSync(join(STATIC, 'oneoff.js'), 'utf8'), context, { filename: 'oneoff.js' });
  return context.window.BuddyOneoff;
}
const none = { sent: 0, ok: 0, gone: 0 };

test('сколько ещё отправлять', () => {
  const O = load();
  assert.equal(O.howLong(100, 14), 'меньше минуты');
  assert.equal(O.howLong(14 * 60 * 25, 14), 'около 25 минут');
  assert.equal(O.howLong(362858, 14), 'около 7 часов');
  assert.equal(O.howLong(14 * 3600 * 21, 14), 'около 21 часа');
});

test('ход отправки: доля дошедших — от тех, чей ответ известен', () => {
  const O = load();
  assert.equal(O.progressLine({ state: 'pending', main: none, rest: none }), '');
  assert.equal(plain(O.progressLine({ state: 'on', main: { sent: 1100, ok: 900, gone: 100 }, rest: none })),
    'Отправлено 1 100, дошло 900 (90%), закрыли бота 100');
});

test('ночь и сбой видны сразу', () => {
  const O = load();
  assert.match(O.liveLine({ state: 'on', left: 5, rate: 14, live: { state: 'hours' } }).text, /продолжим в 10:00/);
  assert.equal(O.liveLine({ state: 'on', left: 5, rate: 14, live: { state: 'error', error: 'нет связи' } }).bad, true);
  assert.equal(O.liveLine({ state: 'pending', left: 5, rate: 14, live: { state: 'pending' } }), null);
});

test('итог — рядом с обычным числом покупок', () => {
  const O = load();
  assert.equal(plain(O.boughtLine({ people: 3, rub: 4500, profit: 400, usual_day: 10.1 })),
    'После письма Premium купили 3 человека на 4 500 ₽, прибыль 400 ₽. Обычно покупают около 10,1 в день');
});
