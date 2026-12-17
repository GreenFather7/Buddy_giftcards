// Проверка блоков GPT на странице проекта (static/gptstats.js): имена моделей, задачи, бесплатное в неделю.
// Запуск: node --test tests/gptstats.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load() {
  const context = vm.createContext({ window: {}, document: {}, Intl, Math, JSON, String, Number });
  vm.runInContext(readFileSync(join(STATIC, 'gptstats.js'), 'utf8'), context, { filename: 'gptstats.js' });
  return context.window.BuddyGptStats;
}

const kit = {
  int: (n) => new Intl.NumberFormat('ru-RU').format(n),
  plural: (n, one, few, many) => {
    const t = Math.abs(n) % 100, u = t % 10;
    if (t > 10 && t < 20) return many;
    return u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  },
};

test('имя модели — без «or:» и поставщика', () => {
  const G = load();
  assert.equal(G.modelName('gpt-luna'), 'gpt-luna');
  assert.equal(G.modelName('or:anthropic/claude-haiku-5.5'), 'claude-haiku-5.5');
  assert.equal(G.modelName(''), '');
});

test('в чём упёрся: задачи по порядку важности, «×2» — если несколько раз', () => {
  const G = load();
  assert.equal(G.taskLine({ chat: 1, image: 2, video: 0, music: 0, voice: 1 }), 'картинки ×2, чат, голос');
  assert.equal(G.taskLine({}), '');
});

test('бесплатно в неделю словами', () => {
  const G = load();
  assert.equal(G.freeLine({ text: 50, photo: 1 }, kit), '50 запросов и 1 фото');
  assert.equal(G.freeLine({ text: 1, photo: 0 }, kit), '1 запрос');
  assert.equal(G.freeLine(null, kit), '');
});
