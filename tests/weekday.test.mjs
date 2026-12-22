// Проверка названий дней недели (static/weekday.js) для сравнения с тем же днём прошлой недели.
// Запуск: node --test tests/weekday.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const FILE = join(dirname(fileURLToPath(import.meta.url)), '..', 'static', 'weekday.js');
const plain = (text) => text.replace(/\s/g, ' ');

function load() {
  const context = vm.createContext({ window: {}, Intl, Date, Number, String });
  vm.runInContext(readFileSync(FILE, 'utf8'), context, { filename: 'weekday.js' });
  return context.window.BuddyWeekday;
}

test('«в прошлый вторник» — в правильном роде и падеже для каждого дня', () => {
  const W = load();
  const week = ['2026-12-21', '2026-12-22', '2026-12-23', '2026-12-24', '2026-12-25', '2026-12-26', '2026-12-27'];
  assert.deepEqual(week.map((day) => W.at(day)), ['в прошлый понедельник', 'в прошлый вторник', 'в прошлую среду',
    'в прошлый четверг', 'в прошлую пятницу', 'в прошлую субботу', 'в прошлое воскресенье']);
  assert.deepEqual(week.map((day) => W.name(day)), ['прошлый понедельник', 'прошлый вторник', 'прошлая среда',
    'прошлый четверг', 'прошлая пятница', 'прошлая суббота', 'прошлое воскресенье']);
  assert.deepEqual(week.map((day) => W.to(day)), ['к прошлому понедельнику', 'к прошлому вторнику', 'к прошлой среде',
    'к прошлому четвергу', 'к прошлой пятнице', 'к прошлой субботе', 'к прошлому воскресенью']);
});

test('с датой — чтобы «прошлый понедельник» не спутать со вчерашним', () => {
  const W = load();
  assert.equal(plain(W.toDate('2026-12-14')), 'к понедельнику 14 дек.');
  assert.equal(plain(W.toDate('2026-12-15')), 'ко вторнику 15 дек.');
  assert.equal(plain(W.toDate('2026-12-16 10:00:00')), 'к среде 16 дек.');
});
