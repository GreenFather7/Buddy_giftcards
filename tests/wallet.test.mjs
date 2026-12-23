// Проверка баланса USDT на главном экране (static/wallet.js). Запуск: node --test tests/wallet.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load() {
  const element = (tag) => ({ tag, kids: [], className: '', textContent: '', append(...n) { this.kids.push(...n); },
    replaceChildren(...n) { this.kids = n; } });
  const context = vm.createContext({ window: {}, Intl, document: { createElement: element } });
  vm.runInContext(readFileSync(join(STATIC, 'wallet.js'), 'utf8'), context, { filename: 'wallet.js' });
  const parts = { sum: element('span'), rows: element('dl'), note: element('p') };
  const box = Object.assign(element('details'), { hidden: true, title: '',
    querySelector: (sel) => parts[sel.replace('.wallet-', '')] });
  return { render: context.window.BuddyWallet.render, box, parts };
}
const plain = (text) => text.replace(/\s/g, ' ');
const DATA = { usdt: 2036.07, age: 60, rows: [{ name: '…aaaa', usdt: 1266.72 }, { name: '…bbbb', usdt: 769.35 }] };

test('сумма в строке, кошельки по отдельности — внутри', () => {
  const { render, box, parts } = load();
  render(box, DATA);
  assert.equal(box.hidden, false);
  assert.equal(plain(parts.sum.textContent), '2 036,07');
  assert.deepEqual(parts.rows.kids.map((k) => plain(k.textContent)), ['…aaaa', '1 266,72', '…bbbb', '769,35']);
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено 1 мин назад');
  assert.equal(box.className, 'wallet');
});

test('нет данных (кошельки не заданы, старый сервер) — строки нет', () => {
  const { render, box } = load();
  for (const nothing of [undefined, null]) { render(box, nothing); assert.equal(box.hidden, true); }
});

test('давно не обновлялось — видно, что цифра старая', () => {
  const { render, box, parts } = load();
  render(box, { ...DATA, age: 3 * 3600 });
  assert.equal(box.className, 'wallet stale');
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено 3 ч назад');
  render(box, { ...DATA, age: 5 });
  assert.equal(parts.note.textContent, 'USDT в сети TON · обновлено только что');
  assert.equal(box.className, 'wallet');
});
