// Проверка входа партнёров (static/partners.js): код из ссылки, сама ссылка и строка состояния.
// Запуск: node --test tests/partners.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

function load() {
  const context = vm.createContext({ window: {}, document: {}, navigator: {}, Math, String, Date, JSON });
  vm.runInContext(readFileSync(join(STATIC, 'partners.js'), 'utf8'), context, { filename: 'partners.js' });
  return context.window.BuddyPartners;
}

const CODE = 'inv-AbCdEfGhIjKlMnOpQrStUvWx';

test('код находится в адресе, в ссылке и во вставленном тексте; чужое не принимается', () => {
  const P = load();
  assert.equal(P.codeFrom('#invite=' + CODE), CODE);
  assert.equal(P.codeFrom('https://crl.buddygpt.ru/stats/#invite=' + CODE), CODE);
  assert.equal(P.codeFrom('  вот ссылка: https://crl.buddygpt.ru/stats/#invite=' + CODE + '\n'), CODE);
  for (const bad of ['', null, undefined, 'пароль-владельца', '#invite=inv-короткий', 'inv-abc']) {
    assert.equal(P.codeFrom(bad), null, String(bad));
  }
});

test('ссылка ведёт на эту же страницу, код — после «#»', () => {
  const P = load();
  assert.equal(P.linkFor('https://crl.buddygpt.ru/stats/', CODE), 'https://crl.buddygpt.ru/stats/#invite=' + CODE);
  assert.equal(P.linkFor('https://crl.buddygpt.ru/stats/#old', CODE), 'https://crl.buddygpt.ru/stats/#invite=' + CODE);
});

test('строка состояния: не входил, был когда, есть неоткрытая ссылка', () => {
  const P = load();
  const now = 1_000_000;
  assert.equal(P.status({ devices: 0, waiting: true }, now), 'ссылка ещё не открыта');
  assert.equal(P.status({ devices: 0, waiting: false }, now), 'ссылка устарела — сделайте новую');
  assert.equal(P.status({ devices: 1, seen: now - 30, waiting: false }, now), 'был только что');
  assert.equal(P.status({ devices: 1, seen: now - 5 * 60, waiting: false }, now), 'был 5 мин назад');
  assert.equal(P.status({ devices: 2, seen: now - 3 * 3600, waiting: true }, now), 'был 3 ч назад · есть неоткрытая ссылка');
  assert.equal(P.status({ devices: 1, seen: now - 4 * 86400, waiting: false }, now), 'был 4 дн назад');
});
