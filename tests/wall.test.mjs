// Проверка расчётов живого экрана (static/wall.js): суша глобуса, круглые суммы, график темпа.
// Запуск: node --test tests/wall.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');            // в суммах стоят неразрывные пробелы

function svgNode(tag) {
  return { tag, attrs: {}, kids: [], textContent: '', setAttribute(key, value) { this.attrs[key] = String(value); }, append(...kids) { this.kids.push(...kids); } };
}

// Страница без браузера: только то, что нужно расчётам. «Уменьшить движение» включено — анимации не запускаются.
function loadWall({ hidden = false } = {}) {
  const shown = { label: '', num: '', count: 0 };
  const milestone = {
    hidden: true, offsetWidth: 0, classList: { add() { shown.count += 1; }, remove() {} },
    querySelector: (selector) => ({ set textContent(value) { shown[selector === '.milestone-num' ? 'num' : 'label'] = value; } }),
  };
  const context = vm.createContext({
    window: { innerWidth: 1200, innerHeight: 800, devicePixelRatio: 1, addEventListener() {} },
    document: { hidden, body: {}, addEventListener() {}, createElementNS: (ns, tag) => svgNode(tag) },
    matchMedia: () => ({ matches: true, addEventListener() {} }),
    performance: { now: () => 0 }, Intl, setTimeout: () => 0, clearTimeout() {}, requestAnimationFrame: () => 0,
  });
  for (const file of ['land.js', 'wall.js']) vm.runInContext(readFileSync(join(STATIC, file), 'utf8'), context, { filename: file });
  const wall = context.window.BuddyWall;
  const noCanvas = { getContext: () => null };
  wall.mount({ space: noCanvas, slot: {}, party: noCanvas, milestone });
  return { wall, shown };
}

test('знакомые места на суше — суша, моря и океаны — нет', () => {
  const { wall } = loadWall();
  const land = { Москва: [37.6, 55.75], Париж: [2.35, 48.85], Новосибирск: [82.9, 55], Сахара: [10, 22], Дели: [77.2, 28.6],
    Денвер: [-105, 39.7], Бразилиа: [-47.9, -15.8], 'Алис-Спрингс': [133.9, -23.7], Антарктида: [0, -80] };
  const water = { Атлантика: [-30, 30], 'Тихий океан': [-150, 0], 'Индийский океан': [80, -30], 'Чёрное море': [34, 43.5],
    Каспий: [50.5, 42], 'Гудзонов залив': [-85, 60], 'Средиземное море': [18, 35] };
  for (const [name, [lon, lat]] of Object.entries(land)) assert.equal(wall.isLand(lon, lat), true, name);
  for (const [name, [lon, lat]] of Object.entries(water)) assert.equal(wall.isLand(lon, lat), false, name);
});

test('шаг круглых сумм за день — от вчерашнего итога, но не мельче 10 000 ₽', () => {
  const { wall } = loadWall();
  assert.equal(wall.dayStep(787386), 100000);
  assert.equal(wall.dayStep(300000), 50000);
  assert.equal(wall.dayStep(50000), 10000);
  assert.equal(wall.dayStep(0), 10000);
});

test('первое обновление ничего не празднует, переход круглой суммы за день — празднует один раз', () => {
  const { wall, shown } = loadWall();
  const day = { day: '2026-06-02', yesterday: 787386, total: 5400000 };
  wall.watch({ ...day, today: 590000 });
  assert.equal(shown.count, 0);
  wall.watch({ ...day, today: 601500 });
  assert.deepEqual([plain(shown.num), shown.label, shown.count], ['600 000 ₽', 'Выручка за сегодня', 1]);
  wall.watch({ ...day, today: 598000 });                      // возврат увёл сумму чуть ниже
  wall.watch({ ...day, today: 603000 });                      // и она снова перешла ту же отметку
  assert.equal(shown.count, 1);
});

test('круглая сумма за всё время важнее дневной, новый день начинает счёт заново', () => {
  const { wall, shown } = loadWall();
  wall.watch({ day: '2026-06-02', yesterday: 787386, today: 690000, total: 5990000 });
  wall.watch({ day: '2026-06-02', yesterday: 787386, today: 705000, total: 6005000 });
  assert.deepEqual([plain(shown.num), shown.label], ['6 000 000 ₽', 'Выручка за всё время']);
  wall.watch({ day: '2026-06-03', yesterday: 800000, today: 120000, total: 6125000 });   // первая сумма нового дня
  assert.equal(shown.count, 1);
  wall.watch({ day: '2026-06-03', yesterday: 800000, today: 205000, total: 6210000 });
  assert.deepEqual([plain(shown.num), shown.count], ['200 000 ₽', 2]);
});

test('пока страница в фоне, круглые суммы не показываются', () => {
  const { wall, shown } = loadWall({ hidden: true });
  wall.watch({ day: '2026-06-02', yesterday: 787386, today: 590000, total: 5400000 });
  wall.watch({ day: '2026-06-02', yesterday: 787386, today: 601500, total: 5411500 });
  assert.equal(shown.count, 0);
});

test('график темпа: линия «сегодня» идёт от нуля до текущего часа, «вчера» — до конца суток', () => {
  const { wall } = loadWall();
  const hours = (fill) => Array.from({ length: 24 }, (unused, hour) => fill(hour));
  let root = null;
  wall.pace({ replaceChildren(node) { root = node; } }, {
    today: hours((hour) => (hour < 12 ? 100 : 0)), yesterday: hours(() => 100), hour: 12, label: 'Темп',
  });
  const path = (cls) => root.kids.find((kid) => kid.attrs.class === cls).attrs.d;
  const points = (d) => d.slice(1).split('L').map((pair) => pair.split(',').map(Number));
  const now = points(path('pace-now')), before = points(path('pace-prev'));
  assert.deepEqual(now[0], [4, 78]);                          // начало суток, ноль
  assert.equal(now.at(-1)[0], 160);                           // полдень — середина оси
  assert.equal(before.at(-1)[0], 316);                        // вчера — до конца суток
  assert.ok(now.at(-1)[1] > before.at(-1)[1]);                // выше по экрану — больше денег: вчера за день набрали больше
  assert.equal(now.at(-1)[1], before[12][1]);                 // к полудню — столько же, сколько вчера
  assert.equal(root.attrs['aria-label'], 'Темп');
});

test('график темпа: линия прошлой недели — до конца суток и в том же масштабе; истории нет — линии нет', () => {
  const { wall } = loadWall();
  const hours = (value) => Array.from({ length: 24 }, () => value);
  let root = null;
  const host = { replaceChildren(node) { root = node; } };
  const path = (cls) => root.kids.find((kid) => kid.attrs.class === cls);
  const last = (cls) => path(cls).attrs.d.slice(1).split('L').at(-1).split(',').map(Number);
  wall.pace(host, { today: hours(0), yesterday: hours(100), week: hours(200), hour: 1, label: 'Темп' });
  assert.equal(last('pace-week')[0], 316);
  assert.ok(last('pace-week')[1] >= 8);                       // самая высокая линия влезает в график
  assert.ok(last('pace-week')[1] < last('pace-prev')[1]);     // неделю назад набрали больше, чем вчера
  wall.pace(host, { today: hours(0), yesterday: hours(100), week: null, hour: 1, label: 'Темп' });
  assert.equal(path('pace-week'), undefined);
});

test('шаг круглых сумм держится весь день, даже если вчерашний итог уточнился', () => {
  const { wall, shown } = loadWall();
  wall.watch({ day: '2026-06-02', yesterday: 787386, today: 590000, total: 5400000 });   // шаг 100 000 ₽
  wall.watch({ day: '2026-06-02', yesterday: 380000, today: 601500, total: 5411500 });   // вчера пересчитали — шаг был бы 50 000 ₽
  assert.deepEqual([plain(shown.num), shown.count], ['600 000 ₽', 1]);
  wall.watch({ day: '2026-06-02', yesterday: 380000, today: 655000, total: 5465000 });   // 650 000 ₽ — не отметка при шаге 100 000 ₽
  assert.equal(shown.count, 1);
});

test('график темпа не ломается, если часов прислали меньше или не прислали вовсе', () => {
  const { wall } = loadWall();
  let root = null;
  wall.pace({ replaceChildren(node) { root = node; } }, { today: [100, 200], yesterday: undefined, hour: 5, label: 'Темп' });
  const drawn = root.kids.filter((kid) => kid.attrs.d).map((kid) => kid.attrs.d).join(' ');
  assert.equal(/NaN|undefined/.test(drawn), false);
});

test('глобус идёт за указателем: вправо — поворот, вниз — мягкий наклон, не больше 40°', () => {
  const { wall } = loadWall();
  const start = Object.freeze({ yaw: 0, tilt: 0 });
  assert.deepEqual({ ...wall.dragged(start, 100, 0, 200) }, { yaw: 0.5, tilt: 0 });      // на полрадиуса — на полрадиана
  const tilted = wall.dragged(start, 0, 50, 200);
  assert.equal(tilted.yaw, 0);
  assert.ok(tilted.tilt > 0.1 && tilted.tilt < 0.125);       // вверх-вниз — вдвое медленнее, чем вбок
  const down = wall.dragged(start, 0, 5000, 200), up = wall.dragged(start, 0, -5000, 200);
  assert.ok(Math.abs(down.tilt - 40 * Math.PI / 180) < 1e-9);
  assert.equal(up.tilt, -down.tilt);
});

test('отпущенный шар сам возвращает обычный наклон', () => {
  const { wall } = loadWall();
  const normal = wall.tiltBack(0, 1e6);                       // через долгое время — обычный наклон
  assert.equal(wall.tiltBack(0.6, 0), 0.6);                   // в момент отпускания — как держали
  assert.ok(Math.abs(wall.tiltBack(0.6, 1) - normal) < Math.abs(0.6 - normal) / 2);   // за секунду — больше половины пути
  assert.ok(Math.abs(wall.tiltBack(-0.6, 6) - normal) < 0.01);
});

test('отпущенный глобус докручивается по инерции и возвращается к медленному вращению', () => {
  const { wall } = loadWall();
  const calm = (seconds) => wall.glide(1, 0, seconds), pushed = (seconds) => wall.glide(1, 2, seconds);
  assert.equal(calm(0), 1);
  assert.ok(Math.abs(calm(600) - 1 - 2 * Math.PI) < 1e-9);    // сам по себе — оборот за десять минут
  assert.ok(pushed(0.2) - calm(0.2) > 0.2);                   // сразу после броска крутится заметно быстрее
  const extra = pushed(30) - calm(30);
  assert.ok(extra > 1 && extra < 4);                          // бросок добавил конечный угол…
  assert.ok(Math.abs(pushed(60) - calm(60) - extra) < 1e-6);  // …и дальше глобус идёт в обычном темпе
});

test('нажатие на глобус отличается от поворота: почти не сдвинули и сразу отпустили', () => {
  const { wall } = loadWall();
  const at = (x, y, ms) => ({ x, y, at: ms });
  assert.equal(wall.tapped(at(100, 100, 0), at(103, 104, 120)), true);
  assert.equal(wall.tapped(at(100, 100, 0), at(130, 100, 120)), false);    // повели — это поворот
  assert.equal(wall.tapped(at(100, 100, 0), at(101, 100, 900)), false);    // держали долго — не нажатие
});
