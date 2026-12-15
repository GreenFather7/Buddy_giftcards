// Проверка значков товаров (static/logos.js): у каждого товара свой логотип, плитка и цвет в style.css.
// Запуск: node --test tests/logos.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const STATIC = join(ROOT, 'static');

// Ровно столько DOM, сколько нужно logos.js: элементы с атрибутами и детьми.
function fakeDocument() {
  const element = (tag) => ({
    tag, attrs: {}, kids: [],
    setAttribute(key, value) { this.attrs[key] = value; },
    append(...nodes) { this.kids.push(...nodes); },
  });
  const body = element('body');
  return { body, createElementNS: (ns, tag) => element(tag), createElement: (tag) => element(tag) };
}

function loadLogos() {
  const document = fakeDocument();
  const context = vm.createContext({ window: {}, document });
  vm.runInContext(readFileSync(join(STATIC, 'logos.js'), 'utf8'), context, { filename: 'logos.js' });
  return { logos: context.window.BuddyLogos, document };
}

// Товары, которые продают боты (их подписи — в dashboard/web.py, LABELS["product"]).
function soldProducts() {
  const web = readFileSync(join(ROOT, 'dashboard', 'web.py'), 'utf8');
  const block = web.slice(web.indexOf('"product": {'), web.indexOf('},', web.indexOf('"product": {')));
  return [...block.matchAll(/"(\w+)":\s*"/g)].map((m) => m[1]).filter((key) => key !== 'product');
}

test('у каждого товара, который продают боты, есть свой значок', () => {
  const { logos } = loadLogos();
  const products = soldProducts();
  assert.ok(products.length >= 13, 'список товаров прочитан: ' + products.join(', '));
  for (const product of products) {
    const kind = logos.kind(product);
    assert.notEqual(kind, 'other', product + ' без значка');
    if (logos.IMAGES[kind]) {                                            // оригинальный значок картинкой
      assert.ok(existsSync(join(STATIC, logos.IMAGES[kind])), kind + ': нет файла ' + logos.IMAGES[kind]);
      continue;
    }
    const glyph = logos.glyphOf(kind);
    assert.ok(glyph.paths.length > 0, kind + ' без контура');
    for (const part of glyph.paths) assert.match(part.d, /^[Mm][\d.\- ]/, kind + ': контур должен начинаться с M');
    assert.match(glyph.box, /^-?[\d.]+ -?[\d.]+ [\d.]+ [\d.]+$/, kind + ': viewBox');
  }
});

test('незнакомый товар получает нейтральную карточку, а не пустое место', () => {
  const { logos } = loadLogos();
  assert.equal(logos.kind('something-new'), 'other');
  assert.equal(logos.glyphOf('other'), logos.LOGOS.card);
  assert.equal(logos.kind(undefined), 'other');
});

test('Xbox и Nintendo — геймпад, а плитки у них разного цвета', () => {
  const { logos } = loadLogos();
  assert.equal(logos.glyphOf(logos.kind('xbox')), logos.LOGOS.gamepad);
  assert.equal(logos.glyphOf(logos.kind('nintendo')), logos.LOGOS.gamepad);
  assert.notEqual(logos.kind('xbox'), logos.kind('nintendo'));
});

test('звёзды, Premium и Gram — оригинальные значки картинкой, остальные — <svg> с контурами', () => {
  const { logos } = loadLogos();
  assert.equal(logos.kind('topup'), 'gram');                              // Gram — кристалл Gram, а не знак TON
  for (const [product, file] of [['stars', 'icons/stars.svg'], ['premium', 'icons/premium.svg'], ['topup', 'icons/gram.svg']]) {
    const img = logos.svg(logos.kind(product));
    assert.equal(img.tag, 'img', product);
    assert.equal(img.src, file, product);
    assert.equal(img.alt, '', product);                                   // подпись рядом, значок — украшение
    assert.equal(img.className, 'logo', product);
  }
  const steam = logos.svg('steam');
  assert.equal(steam.tag, 'svg');
  assert.equal(steam.attrs['aria-hidden'], 'true');
  assert.equal(steam.kids[0].attrs.fill, 'currentColor');                // одноцветный знак красится из CSS
  assert.equal(steam.kids[0].attrs.stroke, undefined);
});

test('у цветных значков есть плитка в style.css, у нейтральных — общая', () => {
  const { logos } = loadLogos();
  const css = readFileSync(join(STATIC, 'style.css'), 'utf8');
  const neutral = new Set(['stars', 'premium', 'gram', 'gplay']);         // многоцветный знак на общей тёмной плитке
  for (const product of soldProducts()) {
    const kind = logos.kind(product);
    const styled = css.includes('.feed-ico[data-logo="' + kind + '"]');
    assert.equal(styled, !neutral.has(kind), kind + (styled ? ': лишний цвет плитки' : ': нет цвета плитки'));
  }
  assert.match(css, /--tile:/);
});
