// Проверка карточки письма о розыгрыше (static/raffle.js): доли, итог дня и что происходит сейчас.
// Запуск: node --test tests/raffle.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const context = vm.createContext({ window: {}, document: {}, Intl, Math, String, Number, Object });
vm.runInContext(readFileSync(join(STATIC, 'raffle.js'), 'utf8'), context, { filename: 'raffle.js' });
const R = context.window.BuddyRaffle;

test('доля купивших; пока никого — прочерк', () => {
  assert.equal(R.share({ people: 240, bought: 6 }), '2,5%');
  assert.equal(R.share({ people: 0, bought: 0 }), '—');
});

test('итог дня словами', () => {
  assert.equal(R.dayLine({ day: '2026-12-28', letter: { people: 243, sent: 243, bought: 7 }, control: { people: 240, bought: 3 } }),
    '28 декабря: с письмом купили 7 из 243, без письма 3 из 240');
  assert.equal(R.dayLine({ day: '2027-01-02', error: 'бот не выбрал подарок для розыгрыша' }),
    '2 января: не отправляли, бот не выбрал подарок для розыгрыша');
  assert.match(R.dayLine({ day: '2026-12-29', letter: { people: 0 }, control: { people: 0 } }), /ещё не отправляли/);
});

test('ушло не всем — это видно', () => {
  assert.equal(R.dayLine({ day: '2026-12-28', letter: { people: 243, sent: 100, bought: 7 }, control: { people: 240, bought: 3 } }),
    '28 декабря: с письмом купили 7 из 243 (ушло 100), без письма 3 из 240');
});

test('пауза, сбой и расписание видны сразу', () => {
  const o = { state: 'on', hour: 19, last: '2027-01-03', live: { state: 'wait' } };
  assert.equal(R.liveLine(o).text, 'Уходит каждый день в 19:00, по 3 января включительно');
  assert.equal(R.liveLine({ ...o, live: { state: 'error', error: 'нет связи' } }).bad, true);
  assert.match(R.liveLine({ ...o, state: 'paused' }).text, /на паузе/);
  assert.equal(R.liveLine({ ...o, state: 'over' }), null);
});
