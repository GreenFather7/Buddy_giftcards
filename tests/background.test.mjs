// Фон за краем страницы: потянули вниз — сверху должен быть тот же чёрный, что у самой страницы.
import { readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';

const read = (name) => readFileSync(new URL('../static/' + name, import.meta.url), 'utf8');
const css = read('style.css').replace(/\/\*[\s\S]*?\*\//g, '');
const html = read('index.html');
const page = css.match(/--page:\s*(#[0-9a-f]{6})/i)[1].toLowerCase();
const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, name, body]) => ({ name: name.trim(), body }));

test('закреплённый слой под страницей — только цвета страницы', () => {
  // айфон при оттягивании держит такие слои на месте, и они выглядывают над страницей
  const under = rules.filter(({ body }) => /position:\s*fixed/.test(body) && /z-index:\s*-/.test(body));
  assert.deepEqual(under.filter(({ body }) => !/background:\s*var\(--page\)\s*;/.test(body)).map(({ name }) => name), []);
});

test('страница, её край и полоса телефона — одного цвета', () => {
  for (const name of ['html', 'body']) {
    const own = rules.filter((rule) => rule.name === name && /background/.test(rule.body));
    assert.ok(own.length && own.every(({ body }) => /background:\s*var\(--page\)\s*;/.test(body)), name);
  }
  const manifest = JSON.parse(read('manifest.webmanifest'));
  assert.equal(html.match(/name="theme-color" content="([^"]+)"/)[1].toLowerCase(), page);
  assert.deepEqual([manifest.background_color.toLowerCase(), manifest.theme_color.toLowerCase()], [page, page]);
});
