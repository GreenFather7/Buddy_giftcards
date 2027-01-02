// Анкета партнёра (static/join.js): чего не хватает в ответах.
// Запуск: node --test tests/join.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load(file) {
  const context = vm.createContext({ window: {}, document: {}, String, Object, Math });
  vm.runInContext(readFileSync(join(STATIC, file), 'utf8'), context, { filename: file });
  return context.window;
}
const plain = (text) => text.replaceAll('\u00a0', ' ');

test('ползунок: от одного человека до тысячи, без пропусков и назад не скачет', () => {
  const { buyersAt, positionOf, FIRST, MOST, END } = load('income.js').BuddyIncome;
  assert.deepEqual([buyersAt(0), buyersAt(END)], [1, MOST]);
  assert.equal(buyersAt(positionOf(FIRST)), FIRST);
  const all = Array.from({ length: END + 1 }, (_, position) => buyersAt(position));
  assert.ok(all.every((count, index) => !index || count >= all[index - 1]));
  for (let count = 1; count <= 100; count++) assert.ok(all.includes(count), 'нет места для ' + count);
  const page = readFileSync(join(STATIC, 'join.html'), 'utf8');
  assert.equal(Number(page.match(/id="buyers"[^>]* max="(\d+)"/)[1]), END);
});

test('ползунок: доход и слово «человек»', () => {
  const { people, verb, income } = load('income.js').BuddyIncome;
  assert.deepEqual([1, 10, 100, 1000].map((count) => plain(income(count))), ['42', '420', '4 200', '42 000']);
  assert.deepEqual([1, 2, 5, 12, 21, 23, 112, 1000].map((count) => plain(people(count))),
    ['1 человек', '2 человека', '5 человек', '12 человек', '21 человек', '23 человека', '112 человек', '1 000 человек']);
  assert.deepEqual([1, 2, 11, 21, 100].map(verb), ['купит', 'купят', 'купят', 'купит', 'купят']);
  const page = plain(readFileSync(join(STATIC, 'join.html'), 'utf8'));
  assert.ok(page.includes('около ' + income(1) + ' ₽'));
});

test('нужны место и число людей, «как» — по желанию', () => {
  const { problems } = load('join.js').BuddyJoin;
  assert.deepEqual({ ...problems({ place: '@my_channel', size: 'm', how: '' }) }, {});
  assert.deepEqual(Object.keys(problems({ place: '  а  ', size: '', how: 'x' })), ['place', 'size']);
  assert.deepEqual(Object.keys(problems({ place: 'друзья', size: '', how: '' })), ['size']);
});

test('в анкете и в письме одни и те же условия: 50% вместо 40%', () => {
  const page = readFileSync(join(STATIC, 'join.html'), 'utf8');
  const server = readFileSync(join(STATIC, '..', 'dashboard', 'joinform.py'), 'utf8');
  for (const text of [page, server]) assert.ok(text.includes('50% прибыли') && /обычн\S*[^.]* 40%/i.test(text));
  assert.ok(page.includes('Спецусловия'));
});

test('на странице и на сервере одни и те же варианты «сколько людей»', () => {
  const page = readFileSync(join(STATIC, 'join.html'), 'utf8');
  const server = readFileSync(join(STATIC, '..', 'dashboard', 'joinform.py'), 'utf8');
  const shown = [...page.matchAll(/value="(\w+)"><span>([^<]+)</g)].map((m) => [m[1], m[2]]);
  const sizes = [...server.match(/SIZES = \{(.+)\}/)[1].matchAll(/"(\w+)": "([^"]+)"/g)].map((m) => [m[1], m[2]]);
  assert.equal(shown.length, 4);
  assert.deepEqual(shown, sizes);
});
