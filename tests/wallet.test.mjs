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
    replaceChildren(...n) { this.kids = n; } });
  const context = vm.createContext({ window: {}, Intl, document: { createElement: element } });
  vm.runInContext(readFileSync(join(STATIC, 'wallet.js'), 'utf8'), context, { filename: 'wallet.js' });
  const parts = { sums: element('span'), rows: element('dl'), note: element('p') };
  const box = Object.assign(element('details'), { hidden: true, querySelector: (sel) => parts[sel.replace('.wallet-', '')] });
  return { render: context.window.BuddyWallet.render, box, parts };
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

test('давно не обновлялось — видно, что цифра старая', () => {
  const { render, box, parts } = load();
  render(box, two(1000, 1000, 3 * 3600));
  assert.equal(box.className, 'wallet stale');
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено 3 ч назад');
  render(box, two(1000, 1000, 5));
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено только что');
  assert.equal(box.className, 'wallet');
});
