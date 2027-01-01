// Анкета партнёра (static/join.js): чего не хватает в ответах.
// Запуск: node --test tests/join.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

test('нужны место и число людей, «как» — по желанию', () => {
  const context = vm.createContext({ window: {}, document: {}, String, Object });
  vm.runInContext(readFileSync(join(STATIC, 'join.js'), 'utf8'), context, { filename: 'join.js' });
  const { problems } = context.window.BuddyJoin;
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
