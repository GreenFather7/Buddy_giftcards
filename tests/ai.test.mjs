// Проверка раздела smartAIbot (static/ai.js): что показывают плитки и блок «Затихли».
// Запуск: node --test tests/ai.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');
const plain = (text) => text.replace(/\s/g, ' ');            // в числах стоят неразрывные пробелы

function loadAI() {
  const context = vm.createContext({ window: {}, document: {}, Intl, Date, Number, Math, JSON, String, Array, Object });
  vm.runInContext(readFileSync(join(STATIC, 'ai.js'), 'utf8'), context, { filename: 'ai.js' });
  return context.window.BuddyAI;
}

const day = (d, active, writers, requests, completed) => ({ day: '2026-12-' + String(d).padStart(2, '0'), active, writers, requests, completed });
const REPORT = {
  as_of: '2026-12-14T16:48:02.56+00:00', time_zone: 'Europe/Moscow',
  daily: [day(7, 1000, 900, 5000, 4950), day(8, 2000, 1800, 6000, 6000), day(9, 1500, 1200, 4000, 3970)],
  today: day(14, 700, 600, 3000, 2990),
  inactivity: { inactive_7d: 650, observed_30d: 1000 },
  inactive_steps: [{ step: 'other_action', people: 400 }, { step: 'message', people: 200 }, { step: 'new_step', people: 50 }],
};

test('плитки: среднее за полный день (не сумма — люди повторяются по дням), сегодня и столбики по дням', () => {
  const sum = loadAI().summary(REPORT);
  const active = sum.metrics.find((m) => m.key === 'active');
  assert.equal(sum.days, 3);
  assert.equal(active.avg, 1500);
  assert.equal(active.today, 700);
  assert.deepEqual(Array.from(active.bars, (b) => b.value), [1000, 2000, 1500]);
  assert.deepEqual([sum.first, sum.last], ['2026-12-07', '2026-12-09']);
  assert.deepEqual(Array.from(sum.metrics, (m) => m.key), ['active', 'writers', 'requests', 'completed']);
});

test('доля готовых генераций — от запусков за те же дни', () => {
  assert.equal(loadAI().summary(REPORT).done, 99.5);          // 14 920 из 15 000 = 99,47%
});

test('затихшие: доля от наблюдавшихся за 30 дней, группы — от затихших, незнакомый шаг читается', () => {
  const sum = loadAI().summary(REPORT);
  assert.deepEqual({ ...sum.quiet }, { people: 650, of: 1000, share: 65 });
  assert.deepEqual(Array.from(sum.steps, (s) => [s.label, s.share]), [['Другое действие', 61.5], ['Сообщение', 30.8], ['new step', 7.7]]);
});

test('пустой отчёт не ломает раздел', () => {
  const sum = loadAI().summary({ daily: [], inactivity: {}, inactive_steps: [] });
  assert.equal(sum.days, 0);
  assert.equal(sum.metrics[0].avg, 0);
  assert.equal(sum.metrics[0].today, null);
  assert.equal(sum.done, 0);
  assert.deepEqual({ ...sum.quiet }, { people: 0, of: 0, share: 0 });
});

test('подписи: день недели с датой и время отчёта по Москве', () => {
  const ai = loadAI();
  assert.match(plain(ai.dayLabel('2026-12-07')), /^пн, 7 дек/);
  assert.match(plain(ai.dayLabel('2026-12-07', true)), /^7 дек/);
  assert.equal(ai.clock(REPORT.as_of, 'Europe/Moscow'), '19:48');
  assert.equal(ai.clock(REPORT.as_of, 'Нет/Такого'), '19:48');   // незнакомый пояс — по Москве
  assert.equal(ai.clock('вчера', 'Europe/Moscow'), '');
});
