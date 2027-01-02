// Анкета партнёра (static/join.js): чего не хватает в ответах.
// Запуск: node --test tests/join.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load() {
  const context = vm.createContext({ window: {}, document: {}, String, Object });
  vm.runInContext(readFileSync(join(STATIC, 'join.js'), 'utf8'), context, { filename: 'join.js' });
  return context.window.BuddyJoin;
}

test('ползунок: люди → заработок, и на странице сразу стоит то же самое', () => {
  const { earnings, steps } = load();
  const page = readFileSync(join(STATIC, 'join.html'), 'utf8');
  const plain = (text) => text.replaceAll('\u00a0', ' ');
  assert.deepEqual([earnings(0).count, plain(earnings(0).money)], ['10 человек', '≈ 420 ₽']);
  assert.deepEqual([plain(earnings(steps - 1).count), plain(earnings(steps - 1).money)], ['1 000 человек', '≈ 42 000 ₽']);
  assert.equal(Number(page.match(/id="buyers"[^>]* max="(\d+)"/)[1]), steps - 1);
  const first = earnings(Number(page.match(/id="buyers"[^>]* value="(\d+)"/)[1]));
  assert.equal(plain(page.match(/id="money"[^>]*>([^<]+)</)[1]), plain(first.money));
  assert.equal(page.match(/id="count">([^<]+)</)[1], first.count);
});

test('нужны место и число людей, «как» — по желанию', () => {
  const { problems } = load();
  assert.deepEqual({ ...problems({ place: '@my_channel', size: 'm', how: '' }) }, {});
  assert.deepEqual(Object.keys(problems({ place: '  а  ', size: '', how: 'x' })), ['place', 'size']);
  assert.deepEqual(Object.keys(problems({ place: 'друзья', size: '', how: '' })), ['size']);
});

test('на странице и на сервере одни и те же варианты «сколько людей»', () => {
  const page = readFileSync(join(STATIC, 'join.html'), 'utf8');
  const server = readFileSync(join(STATIC, '..', 'dashboard', 'joinform.py'), 'utf8');
  const shown = [...page.matchAll(/value="(\w+)"><span>([^<]+)</g)].map((m) => [m[1], m[2]]);
  const sizes = [...server.match(/SIZES = \{(.+)\}/)[1].matchAll(/"(\w+)": "([^"]+)"/g)].map((m) => [m[1], m[2]]);
  assert.equal(shown.length, 4);
  assert.deepEqual(shown, sizes);
});
