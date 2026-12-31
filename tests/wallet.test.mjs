// Проверка баланса USDT на главном экране (static/wallet.js). Запуск: node --test tests/wallet.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load() {
  const element = (tag) => ({ tag, kids: [], className: '', textContent: '', title: '', append(...n) { this.kids.push(...n); },
    replaceChildren(...n) { this.kids = n; }, get children() { return this.kids; } });
  const clock = { now: 1e12 };
  const context = vm.createContext({ window: {}, Intl, Date: { now: () => clock.now }, document: { createElement: element } });
  vm.runInContext(readFileSync(join(STATIC, 'wallet.js'), 'utf8'), context, { filename: 'wallet.js' });
  const parts = { sums: element('span'), rows: element('dl'), note: element('p') };
  const box = Object.assign(element('details'), { hidden: true, querySelector: (sel) => parts[sel.replace('.wallet-', '')] });
  return { render: context.window.BuddyWallet.render, box, parts, clock };
}
const plain = (text) => text.replace(/\s/g, ' ');
const two = (first, second, age = 60) => ({ usdt: first + second, age,
  rows: [{ name: '…aaaa', usdt: first }, { name: '…bbbb', usdt: second }] });
/** Суммы в строке: [текст, красная ли] */
const sums = (parts) => parts.sums.kids.map((k) => [plain(k.kids[1].textContent), /\blow\b/.test(k.className)]);

test('кошельки в строке — по отдельности, внутри — имена и всего', () => {
  const { render, box, parts } = load();
  render(box, two(1266.72, 769.35));
  assert.equal(box.hidden, false);
  assert.deepEqual(sums(parts), [['1 266,72', false], ['769,35', false]]);
  assert.equal(parts.sums.kids[0].kids[0].src, 'icons/usdt-ton.svg');
  assert.deepEqual(parts.rows.kids.map((k) => plain(k.textContent)), ['…aaaa', '1 266,72', '…bbbb', '769,35', 'всего', '2 036,07']);
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено 1 мин назад');
  assert.equal(box.className, 'wallet');
});

test('на кошельке меньше 300 — красный только он, ровно 300 — ещё нет', () => {
  const { render, box, parts } = load();
  render(box, two(1266.72, 299.99));
  assert.deepEqual(sums(parts), [['1 266,72', false], ['299,99', true]]);
  assert.equal(parts.sums.kids[1].title, 'Меньше 300 USDT');
  assert.deepEqual(parts.rows.kids.filter((k) => k.className === 'low').map((k) => plain(k.textContent)), ['299,99']);
  render(box, two(300, 0));
  assert.deepEqual(sums(parts), [['300,00', false], ['0,00', true]]);
});

test('нет данных (кошельки не заданы, старый сервер) — строки нет', () => {
  const { render, box } = load();
  for (const nothing of [undefined, null]) { render(box, nothing); assert.equal(box.hidden, true); }
});

test('обновление меняет только цифры: значки те же, не скачиваются заново и не мигают', () => {
  const { render, box, parts } = load();
  render(box, two(1266.72, 769.35));
  const before = [...parts.sums.kids], icons = before.map((k) => k.kids[0]), names = [...parts.rows.kids];
  render(box, two(1200, 250));
  assert.deepEqual(sums(parts), [['1 200,00', false], ['250,00', true]]);
  parts.sums.kids.forEach((k, i) => { assert.equal(k, before[i]); assert.equal(k.kids[0], icons[i]); });
  parts.rows.kids.forEach((k, i) => assert.equal(k, names[i]));
  render(box, two(1200, 900));
  assert.deepEqual(sums(parts)[1], ['900,00', false]);                       // пополнили — снова обычный
  assert.equal(parts.sums.kids[1].title, '');
});

test('сервер перезапустился и ещё не знает остатка — прошлая цифра на месте, её возраст растёт', () => {
  const { render, box, parts, clock } = load();
  render(box, two(1266.72, 769.35, 60));
  clock.now += 4 * 60 * 1000;
  render(box, null);
  assert.equal(box.hidden, false);
  assert.equal(sums(parts).length, 2);
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено 5 мин назад');
});

test('давно не обновлялось — видно, что цифра старая', () => {
  const { render, box, parts } = load();
  render(box, two(1000, 1000, 3 * 3600));
  assert.equal(box.className, 'wallet stale');
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено 3 ч назад');
  render(box, two(1000, 1000, 5));
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено только что');
  assert.equal(box.className, 'wallet');
});

test('четыре кошелька — четыре суммы в строке и четыре имени внутри', () => {
  const { render, box, parts } = load();
  const rows = [['…aaaa', 1200.25], ['…bbbb', 540.1], ['…cccc', 285.76], ['…dddd', 1402.4]].map(([name, usdt]) => ({ name, usdt }));
  render(box, { usdt: 3428.51, age: 5, rows });
  assert.deepEqual(sums(parts), [['1 200,25', false], ['540,10', false], ['285,76', true], ['1 402,40', false]]);
  assert.equal(parts.rows.kids.length, 10);
  assert.equal(plain(parts.rows.kids.at(-1).textContent), '3 428,51');
});
