// Проверка «звездопада за день» (static/replay.js): как оплаты дня раскладываются по времени повтора.
// Запуск: node --test tests/replay.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');

function loadReplay() {
  const context = vm.createContext({
    window: {}, document: { hidden: false, addEventListener() {} }, Intl,
    performance: { now: () => 0 }, requestAnimationFrame: () => 0, cancelAnimationFrame() {}, setTimeout: () => 0, clearTimeout() {},
  });
  vm.runInContext(readFileSync(join(STATIC, 'replay.js'), 'utf8'), context, { filename: 'replay.js' });
  return context.window.BuddyReplay;
}
const HOUR = 3600;

test('оплаты идут в порядке дня, время сжато равномерно, сумма копится до итога', () => {
  const replay = loadReplay();
  const plan = replay.plan({ until: 12 * HOUR, orders: [[0, 100], [6 * HOUR, 250], [12 * HOUR, 650]] });
  assert.equal(plan.duration, 12000);                         // мало оплат — повтор короткий, но не мгновенный
  assert.deepEqual(Array.from(plan.shots, (shot) => shot.at), [0, 6000, 12000]);
  assert.deepEqual(Array.from(plan.shots, (shot) => shot.sum), [100, 350, 1000]);
  assert.deepEqual(Array.from(plan.shots, (shot) => shot.count), [1, 2, 3]);
  assert.deepEqual([plan.total, plan.count], [1000, 3]);
});

test('длинный день укладывается в 45 секунд, очень много оплат летят общими кометами', () => {
  const replay = loadReplay();
  const day = (n) => ({ until: 24 * HOUR, orders: Array.from({ length: n }, (unused, i) => [Math.floor(i * 24 * HOUR / n), 100]) });
  const busy = replay.plan(day(600));
  assert.equal(busy.duration, 45000);
  assert.equal(busy.shots.length, 600);
  const huge = replay.plan(day(5000));
  assert.ok(huge.shots.length <= 900);
  assert.deepEqual([huge.total, huge.count, huge.shots.at(-1).sum], [500000, 5000, 500000]);   // ни одна оплата не потерялась
  assert.ok(huge.shots.every((shot) => shot.at >= 0 && shot.at <= huge.duration));
});

test('суммы подписываются не у каждой кометы: в каждом отрезке времени — только у самой крупной оплаты', () => {
  const replay = loadReplay();
  const orders = Array.from({ length: 600 }, (unused, i) => [i * 144, i === 300 ? 99000 : 100 + (i % 7)]);
  const plan = replay.plan({ until: 24 * HOUR, orders });
  const labelled = plan.shots.filter((shot) => shot.labelled);
  assert.ok(labelled.length > 40 && labelled.length < 130);
  assert.ok(labelled.some((shot) => shot.rub === 99000));
  for (let i = 1; i < labelled.length; i++) assert.ok(labelled[i].at - labelled[i - 1].at > 1);
});

test('часы повтора и подписи', () => {
  const replay = loadReplay();
  const plan = replay.plan({ until: 18 * HOUR, orders: [[9 * HOUR, 500], [18 * HOUR - 1, 1500]] });
  assert.equal(replay.clockAt(plan, 0), '00:00');
  assert.equal(replay.clockAt(plan, plan.duration / 2), '09:00');
  assert.equal(replay.clockAt(plan, plan.duration * 3), '18:00');          // после конца часы стоят на конце дня
  assert.equal(plain(replay.shotText({ rub: 1500, labelled: true })), '+1 500 ₽');
  assert.equal(replay.shotText({ rub: 1500, labelled: false }), '');
});

test('пустой день — пустой повтор без ошибок', () => {
  const replay = loadReplay();
  const plan = replay.plan({ until: 0, orders: [] });
  assert.deepEqual([plan.shots.length, plan.total, plan.count], [0, 0, 0]);
});

test('пропущенные оплаты летят подряд, а счётчик дня растёт только на сегодняшние', () => {
  const replay = loadReplay();
  const plan = replay.planMissed({ today: 5000, orders: [[900, 0], [100, 1], [400, 1]] });   // [₽, входит ли в сегодня]
  assert.deepEqual([plan.count, plan.total, plan.base], [3, 1400, 4500]);
  assert.deepEqual(Array.from(plan.shots, (shot) => shot.sum), [4500, 4600, 5000]);          // вчерашняя оплата счётчик дня не двигает
  assert.deepEqual(Array.from(plan.shots, (shot) => shot.count), [1, 2, 3]);
  assert.deepEqual(Array.from(plan.shots, (shot) => shot.rub), [900, 100, 400]);
  assert.ok(plan.shots.every((shot) => shot.labelled));                                      // оплат мало — подписана каждая
  assert.ok(plan.shots[0].at > 0 && plan.shots[0].at < 1500);                                // первая вылетает почти сразу
  for (let i = 1; i < plan.shots.length; i++) assert.ok(plan.shots[i].at > plan.shots[i - 1].at);
  assert.ok(plan.shots.at(-1).at <= plan.duration);
});

test('одна пропущенная оплата — секунда-другая, тысячи — не дольше 20 секунд и общими кометами', () => {
  const replay = loadReplay();
  const one = replay.planMissed({ today: 550, orders: [[550, 1]] });
  assert.ok(one.duration <= 2000);
  assert.deepEqual([one.shots.length, one.base, one.shots[0].sum], [1, 0, 550]);
  const many = replay.planMissed({ today: 1000, orders: Array.from({ length: 3000 }, () => [100, 0]) });
  assert.ok(many.duration <= 20000);
  assert.ok(many.shots.length <= 400);
  assert.deepEqual([many.count, many.total, many.base, many.shots.at(-1).count], [3000, 300000, 1000, 3000]);
  const odd = replay.planMissed({ today: 0, orders: [[100, 1]] });                           // счётчик не уходит ниже нуля
  assert.equal(odd.base, 0);
  assert.deepEqual([replay.planMissed({ today: 10, orders: [] }).shots.length], [0]);
});

test('подпись под счётчиком: сколько оплат прилетело из пропущенных', () => {
  const replay = loadReplay();
  const plan = replay.planMissed({ today: 5000, orders: [[900, 0], [100, 1], [400, 1]] });
  assert.equal(plain(replay.missedText(plan, null)), 'Пока вас не было: 0 из 3 оплат · +1 400 ₽');
  assert.equal(plain(replay.missedText(plan, plan.shots[1])), 'Пока вас не было: 2 из 3 оплат · +1 400 ₽');
  assert.equal(plain(replay.missedText(plan, plan.shots[2])), 'Пока вас не было: 3 оплаты · +1 400 ₽');
  const one = replay.planMissed({ today: 550, orders: [[550, 1]] });
  assert.equal(plain(replay.missedText(one, one.shots[0])), 'Пока вас не было: 1 оплата · +550 ₽');
  const eleven = replay.planMissed({ today: 0, orders: Array.from({ length: 11 }, () => [10, 0]) });
  assert.equal(plain(replay.missedText(eleven, eleven.shots[10])), 'Пока вас не было: 11 оплат · +110 ₽');
});

test('отметка «досмотрели до сюда»: время последней оплаты ленты и номера оплат той же секунды', () => {
  const replay = loadReplay();
  const feed = [{ id: 'T-7', seen: '2026-06-01 12:00:30' }, { id: '15', seen: '2026-06-01 12:00:30' }, { id: 'G-2', seen: '2026-06-01 11:58:00' }];
  const mark = replay.markOf(feed);
  assert.deepEqual({ at: mark.at, ids: Array.from(mark.ids) }, { at: '2026-06-01 12:00:30', ids: ['T-7', '15'] });
  assert.equal(replay.markOf([]), null);
  // не видели: всё, что позже отметки, и оплаты той же секунды с другими номерами
  const unseen = (order) => replay.isUnseen(mark, order);
  assert.equal(unseen({ id: '16', seen: '2026-06-01 12:00:31' }), true);
  assert.equal(unseen({ id: '16', seen: '2026-06-01 12:00:30' }), true);
  assert.equal(unseen({ id: '15', seen: '2026-06-01 12:00:30' }), false);
  assert.equal(unseen({ id: 'G-2', seen: '2026-06-01 11:58:00' }), false);
});

test('отметка из памяти устройства: нет или испорчена — считаем с начала сегодняшнего дня', () => {
  const replay = loadReplay();
  const now = '2026-06-01 14:20:00';
  const read = (text) => { const mark = replay.readMark(text, now); return { at: mark.at, ids: Array.from(mark.ids) }; };
  assert.deepEqual(read(JSON.stringify({ at: '2026-05-30 08:00:00', ids: [15, 'G-2'] })), { at: '2026-05-30 08:00:00', ids: ['15', 'G-2'] });
  const fresh = { at: '2026-06-01 00:00:00', ids: [] };
  for (const text of [null, '', 'не json', '{"at":5}', '{"at":"вчера","ids":[]}', '{"at":"2026-05-30 08:00:00"}']) assert.deepEqual(read(text), fresh);
});
