// Проверка окна «Виджет» (static/widget.js): готовый текст для Scriptable и строка про телефон.
// Запуск: node --test tests/widget.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load() {
  const context = vm.createContext({ window: {}, document: {}, navigator: {}, Intl, Math, String, Date, JSON });
  vm.runInContext(readFileSync(join(STATIC, 'widget.js'), 'utf8'), context, { filename: 'widget.js' });
  return context.window.BuddyWidget;
}

test('в текст виджета встают адрес страницы и код, меток не остаётся', () => {
  const W = load();
  const text = W.fill(readFileSync(join(STATIC, 'scriptable.js'), 'utf8'), 'https://example.test/stats/?x=1#trend', 'wcode-abc');
  assert.ok(text.includes("const BASE = 'https://example.test/stats/';"));
  assert.ok(text.includes("const CODE = 'wcode-abc';"));
  assert.ok(!text.includes('__'));
});

test('про телефон: когда подключён и давно ли обновлялся', () => {
  const W = load(), now = Date.UTC(2026, 11, 22, 12) / 1000;
  const plain = (p) => W.status(p, now).replace(/\s/g, ' ');
  assert.equal(plain({ created: now - 86400, seen: now - 420 }), 'подключён 21 дек. · обновлялся 7 мин назад');
  assert.equal(plain({ created: now, seen: now + 5 }), 'подключён 22 дек. · обновлялся только что');
  assert.equal(plain({ created: now, seen: now - 3 * 86400 }), 'подключён 22 дек. · обновлялся 3 дн назад');
});
