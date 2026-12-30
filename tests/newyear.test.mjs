// Проверка карточки новогоднего письма GPT-бота (static/newyear.js): что пишем до, во время и после отправки.
// Запуск: node --test tests/newyear.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');
const waves = [{ at: '11:00', total: 10500 }, { at: '16:00', total: 10500 }];

function load() {
  const context = vm.createContext({ window: {}, document: {}, Intl, Math, String, Number });
  for (const name of ['oneoff.js', 'newyear.js']) vm.runInContext(readFileSync(join(STATIC, name), 'utf8'), context, { filename: name });
  return context.window.BuddyNewYear;
}

test('до отправки сказано, чего ждём', () => {
  const N = load(), o = { waves, main: { sent: 0 }, left: 21000, rate: 14 };
  assert.match(N.liveLine({ ...o, state: 'pending' }).text, /Без вашего «Одобрить»/);
  assert.equal(N.liveLine({ ...o, state: 'on', live: { state: 'hours' } }).text, 'Одобрено. Начнём 31 декабря в 11:00');
});

test('между половинами, ожидание суток и сбой', () => {
  const N = load(), o = { waves, main: { sent: 10500 }, left: 41, rate: 14, state: 'on' };
  assert.match(N.liveLine({ ...o, live: { state: 'soon' } }).text, /в 16:00$/);
  assert.match(N.liveLine({ ...o, live: { state: 'held' } }).text, /41 человек/);
  assert.equal(N.liveLine({ ...o, live: { state: 'sending' } }).text, 'Отправляем. Одна половина уходит за 13 минут');
  assert.equal(N.liveLine({ ...o, live: { state: 'error', error: 'нет связи' } }).bad, true);
  assert.equal(N.liveLine({ ...o, state: 'over', live: { state: 'over' } }), null);
});

test('итог — рядом с обычным днём и с половиной без письма', () => {
  const N = load();
  assert.equal(plain(N.boughtLine({ people: 12, rub: 3400, usual_day: 9.6 })),
    'После письма GPT-боту заплатили 12 человек на 3 400 ₽. Обычно платят около 9,6 в день');
  assert.deepEqual([...N.effectLines({ from: '11:00', to: '16:00', halves: [{ total: 10000, did: 500, paid: 8 }, { total: 10000, did: 200, paid: 3 }] })],
    ['С 11:00 до 16:00 что-то сделали в боте: с письмом 5%, без письма 2%', 'Заплатили: с письмом 8, без письма 3']);
  assert.equal(N.effectLines(null).length, 0);
});
