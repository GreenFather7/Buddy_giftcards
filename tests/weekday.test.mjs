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

test('«обычно по вторникам» и «последних вторников» — для каждого дня', () => {
  const W = load();
  const week = ['2026-12-21', '2026-12-22', '2026-12-23', '2026-12-24', '2026-12-25', '2026-12-26', '2026-12-27'];
  assert.deepEqual(week.map((day) => W.usually(day)), ['обычно по понедельникам', 'обычно по вторникам', 'обычно по средам',
    'обычно по четвергам', 'обычно по пятницам', 'обычно по субботам', 'обычно по воскресеньям']);
  assert.deepEqual(week.map((day) => W.many(day)), ['понедельников', 'вторников', 'сред', 'четвергов', 'пятниц', 'суббот', 'воскресений']);
  assert.deepEqual(week.map((day) => W.last(day)), ['Последний понедельник', 'Последний вторник', 'Последняя среда',
    'Последний четверг', 'Последняя пятница', 'Последняя суббота', 'Последнее воскресенье']);
});

// Два месяца подряд: по вторникам 100, 200, 300… (чем свежее, тем больше), в остальные дни по 50.
function history(today = '2026-12-22') {
  const days = [];
  const end = Date.UTC(2026, 11, 22);
  for (let ago = 70; ago >= 0; ago--) {
    const date = new Date(end - ago * 864e5), k = date.toISOString().slice(0, 10), tuesday = date.getUTCDay() === 2;
    const rub = tuesday ? 1100 - ago / 7 * 100 : 50;
    days.push({ k, rub, orders: 1, ...(tuesday ? { same: { rub: rub / 2, orders: 1 } } : {}) });
  }
  return { now: today + ' 10:49:00', today, weeks: 8, least: 4, days };
}

test('сводка дня недели: обычная сумма, сегодня к этому часу и место среди таких же дней', () => {
  const W = load();
  const t = W.summary(history(), 2, 'rub');
  assert.equal(t.isToday, true);
  assert.equal(t.days.length, 11);                          // 10 прошлых вторников и сегодняшний
  assert.equal(t.usual, 650);                               // середина последних восьми: 300…1000
  assert.equal(t.now, 550);                                 // сегодня к этому часу
  assert.equal(t.before, 325);                              // обычно к этому часу
  assert.deepEqual({ ...t.recent }, { less: 8, of: 8 });
  assert.deepEqual({ ...t.ever }, { less: 10, of: 10 });
});

test('другой день недели сравнивается целыми днями', () => {
  const W = load();
  const m = W.summary(history(), 1, 'rub');
  assert.equal(m.isToday, false);
  assert.equal(m.day, '2026-12-21');
  assert.deepEqual([m.now, m.before, m.usual], [50, 50, 50]);
  assert.deepEqual({ ...m.recent }, { less: 0, of: 7 });       // сам с собой не сравнивается
});

test('истории мало — обычного дня нет', () => {
  const W = load();
  const rep = history();
  const t = W.summary({ ...rep, days: rep.days.slice(-22) }, 2, 'rub');   // три прошлых вторника
  assert.equal(t.usual, null);
  assert.equal(t.before, null);
  assert.equal(W.summary({ ...rep, days: [] }, 2, 'rub'), null);
});

test('место словами', () => {
  const W = load();
  const say = (less, of, lessEver, ofEver, isToday = true) => W.rank({ day: '2026-12-22', isToday,
    recent: { less, of }, ever: { less: lessEver, of: ofEver } });
  assert.equal(say(6, 8, 58, 62), 'К этому часу лучше, чем 6 из 8 последних вторников. За всё время — лучше, чем 58 из 62.');
  assert.equal(say(8, 8, 62, 62), 'К этому часу лучше всех 8 последних вторников и всех 62 за всё время.');
  assert.equal(say(0, 8, 20, 62), 'К этому часу слабее всех 8 последних вторников. За всё время — лучше, чем 20 из 62.');
  assert.equal(say(3, 7, 40, 61, false), 'Лучше, чем 3 из 7 последних вторников. За всё время — лучше, чем 40 из 61.');
  assert.equal(say(3, 5, 3, 5), 'К этому часу лучше, чем 3 из 5 последних вторников.');      // вся история — эти же дни
  assert.equal(say(0, 0, 0, 0), '');
});
