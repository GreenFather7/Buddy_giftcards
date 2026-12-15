// Проверка подписи покупателя (static/people.js): имя, буква для кружка, ссылка на чат.
// Запуск: node --test tests/people.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load() {
  const context = vm.createContext({ window: {}, document: {}, Array, String, Number, Set });
  vm.runInContext(readFileSync(join(STATIC, 'people.js'), 'utf8'), context, { filename: 'people.js' });
  return context.window.BuddyPeople;
}

test('имя: сначала имя, потом ник, потом ID', () => {
  const P = load();
  assert.equal(P.displayName({ name: 'Мария', username: 'masha' }, 5), 'Мария');
  assert.equal(P.displayName({ name: '', username: 'masha' }, 5), '@masha');
  assert.equal(P.displayName({ name: '', username: '' }, 5), 'ID 5');
  assert.equal(P.displayName(undefined, 5), 'ID 5');
});

test('буква в кружке: первая буква имени или ника, эмодзи целиком', () => {
  const P = load();
  assert.equal(P.initial({ name: ' мария' }), 'М');
  assert.equal(P.initial({ name: '', username: 'kate' }), 'K');
  assert.equal(P.initial({ name: '🦊 Лиса' }), '🦊');
  assert.equal(P.initial(null), '#');
});

test('чат — только по настоящему нику', () => {
  const P = load();
  assert.equal(P.chatUrl({ username: 'masha_star' }), 'https://t.me/masha_star');
  for (const bad of ['', 'ab', 'evil.com/x', 'a b c d', 'javascript:alert(1)', 'x'.repeat(40)]) {
    assert.equal(P.chatUrl({ username: bad }), null, bad);
  }
  assert.equal(P.chatUrl(null), null);
});
