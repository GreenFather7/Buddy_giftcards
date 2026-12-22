// Проверка виджета для айфона (static/scriptable.js) на поддельном Scriptable: подключение, обрыв связи, все размеры.
// Запуск: node --test tests/scriptable.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { run, SUMMARY } from './scriptable-fake.mjs';

const ok = (path, req) => {
  if (path === 'api/widget/key') return [200, { key: 'wkey-secret' }];
  return req.headers.Authorization === 'Bearer wkey-secret' ? [200, SUMMARY] : [401, { error: 'Виджет отключён.' }];
};
const connected = () => ({ keys: { 'buddy-stats-widget': 'wkey-secret' }, files: {} });

test('первый запуск меняет код на ключ, прячет ключ и показывает виджет', async () => {
  const memory = { keys: {}, files: {} };
  const out = await run({ answer: ok, memory });
  assert.deepEqual(out.calls, ['POST api/widget/key', 'GET api/widget']);
  assert.equal(memory.keys['buddy-stats-widget'], 'wkey-secret');
  assert.match(out.alerts[0], /^Готово/);
  assert.ok(out.presented.texts().includes('53 384 ₽'));
  assert.ok(!JSON.stringify(memory.files).includes('wkey'));          // в файле — только суммы
});

test('дальше код не нужен: сразу цифры по ключу', async () => {
  const out = await run({ family: 'small', answer: ok, memory: connected(), code: 'wcode-старый' });
  assert.deepEqual(out.calls, ['GET api/widget']);
  const texts = out.widget.texts();
  assert.deepEqual(texts, ['СЕГОДНЯ', '11:20', '53 384 ₽', '▲ 2%', 'вчера', '▲ 5%', 'неделю назад', '▲ 31%', 'обычно']);
  const minutes = (out.widget.refreshAfterDate - Date.now()) / 60000;
  assert.ok(minutes > 9 && minutes <= 10);
});

test('средний и большой: суммы для сравнения, проекты и целые дни', async () => {
  const medium = (await run({ family: 'medium', answer: ok, memory: connected() })).widget.texts();
  assert.ok(medium.includes('обычно 40 805 ₽') && medium.includes('неделю назад 50 677 ₽'));
  const large = (await run({ family: 'large', answer: ok, memory: connected() })).widget.texts();
  for (const text of ['ПО ПРОЕКТАМ', '251 ₽', 'ЗА ВЕСЬ ДЕНЬ', '189 104 ₽', '168 741 ₽', '160', '326 ₽']) assert.ok(large.includes(text), text);
  const huge = (await run({ family: 'extraLarge', answer: ok, memory: connected() })).widget.texts();
  assert.deepEqual(huge, large);
});

test('экран блокировки: одна сумма и сравнение с обычным днём', async () => {
  const texts = async (family) => (await run({ family, answer: ok, memory: connected() })).widget.texts();
  assert.deepEqual(await texts('accessoryInline'), ['53 384 ₽ ▲ 31%']);
  assert.deepEqual(await texts('accessoryCircular'), ['53 тыс', '▲ 31%']);
  assert.deepEqual(await texts('accessoryRectangular'), ['Buddy · сегодня', '53 384 ₽', '▲ 31% к обычному']);
});

test('нет сети — последние цифры с их временем, за прошлый день — с датой', async () => {
  const memory = connected();
  await run({ family: 'small', answer: ok, memory });
  const offline = () => { throw new Error('нет сети'); };
  assert.equal((await run({ family: 'small', answer: offline, memory })).widget.texts()[1], '11:20');
  assert.equal((await run({ family: 'small', answer: () => [502, '<html>'], memory })).widget.texts()[2], '53 384 ₽');
  memory.files['/docs/buddy-widget.json'] = JSON.stringify({ ...SUMMARY, now: '2026-12-01 23:50:00' });
  assert.equal((await run({ family: 'small', answer: offline, memory })).widget.texts()[0], 'ЗА 1.12');
});

test('телефон отключили — старые цифры стираются, виджет говорит, что делать', async () => {
  const memory = connected();
  await run({ family: 'small', answer: ok, memory });
  const refuse = (path) => [401, { error: path.endsWith('key') ? 'Код уже использован.' : 'Виджет отключён.' }];
  for (const family of ['small', 'medium', 'large']) {
    assert.deepEqual((await run({ family, answer: refuse, memory })).widget.texts(), ['Buddy', 'Код уже использован.']);
  }
  assert.deepEqual(memory, { keys: {}, files: {} });
  assert.deepEqual((await run({ family: 'accessoryInline', answer: refuse, memory })).widget.texts(), ['Buddy: нет данных']);
});

test('истории мало и ночь без оплат — без ошибок', async () => {
  const empty = { ...SUMMARY, now: SUMMARY.now.slice(0, 10) + ' 00:00:05', today: 0, yesterday: { same: 0, day: 100 }, week: null, usual: null,
    pace: { today: Array(24).fill(0), week: null }, projects: [['Звёзды', 0]], day: { orders: 0, avg: 0, profit: 0, new_buyers: null } };
  const answer = () => [200, empty];
  for (const family of ['small', 'medium', 'large', 'accessoryInline', 'accessoryCircular', 'accessoryRectangular']) {
    const texts = (await run({ family, answer, memory: connected() })).widget.texts();
    assert.ok(!texts.some((t) => /NaN|undefined|null|Infinity/.test(t)), family + ': ' + texts.join(' | '));
  }
});
