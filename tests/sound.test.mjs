// Проверка звука оплат (static/sound.js) на подставном звуковом движке: когда звенит, когда молчит.
// Запуск: node --test tests/sound.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const STATIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'static');

class Param { setValueAtTime() {} exponentialRampToValueAtTime() {} }
class Node {
  constructor(kind, log) { this.kind = kind; this.log = log; this.gain = new Param(); this.frequency = new Param(); }
  connect(next) { return next; }
  start(at) { this.log.push(this.kind); }
  stop() {}
}
class FakeAudio {
  constructor() { this.state = 'suspended'; this.currentTime = 0; this.sampleRate = 44100; this.destination = {}; this.log = []; FakeAudio.last = this; }
  createOscillator() { return new Node('osc', this.log); }
  createGain() { return new Node('gain', this.log); }
  createBiquadFilter() { return new Node('filter', this.log); }
  createBufferSource() { return new Node('src', this.log); }
  createBuffer(channels, length) { return { getChannelData: () => new Float32Array(length) }; }
  resume() { this.state = 'running'; return Promise.resolve(); }
  suspend() { this.state = 'suspended'; return Promise.resolve(); }
}

function loadSound({ stored = null } = {}) {
  const clock = { t: 1000 };
  const listeners = {};
  const store = new Map(stored == null ? [] : [['buddySound', stored]]);
  const button = {
    attrs: {}, classes: new Set(), title: '', handlers: {}, contains: (node) => node === button,
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(type, fn) { this.handlers[type] = fn; },
    classList: { toggle(name, onoff) { if (onoff) button.classes.add(name); else button.classes.delete(name); } },
  };
  const document = { hidden: false, addEventListener(type, fn) { listeners[type] = fn; } };
  const context = vm.createContext({
    window: { AudioContext: FakeAudio }, document, Math, Number, String,
    performance: { now: () => clock.t },
    localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, v) },
  });
  vm.runInContext(readFileSync(join(STATIC, 'sound.js'), 'utf8'), context, { filename: 'sound.js' });
  const sound = context.window.BuddySound;
  sound.mount(button);
  const touch = (target = null) => listeners.pointerdown({ target });
  const oscillators = () => FakeAudio.last.log.filter((kind) => kind === 'osc').length;
  return { sound, clock, touch, button, document, store, oscillators };
}

test('до касания страницы браузер звук не разрешает — монеты молчат, кнопка мигает', () => {
  FakeAudio.last = null;
  const { sound, button } = loadSound();
  assert.equal(sound.coin('+500 ₽'), false);
  assert.equal(FakeAudio.last, null);                      // звуковой движок даже не создавался
  assert.ok(button.classes.has('locked'));
  assert.equal(button.attrs['aria-pressed'], 'true');      // по умолчанию звук включён
});

test('после касания монета звенит; крупная оплата — двумя ударами', async () => {
  const { sound, clock, touch, oscillators, button } = loadSound();
  touch();
  await new Promise((done) => setTimeout(done, 0));        // браузер разрешает звук не сразу, а следом
  assert.ok(!button.classes.has('locked'));
  assert.equal(sound.coin('+500 ₽'), true);
  assert.equal(oscillators(), 4);                          // один удар — четыре призвука колокольчика
  clock.t += 500;
  assert.equal(sound.coin('+2 430 ₽'), true);
  assert.equal(oscillators(), 4 + 8);
});

test('частые монеты (звездопад) не сливаются в шум', () => {
  const { sound, clock, touch } = loadSound();
  touch();
  assert.equal(sound.coin('+81 ₽'), true);
  clock.t += 40;
  assert.equal(sound.coin('+81 ₽'), false);
  clock.t += 60;
  assert.equal(sound.coin('+81 ₽'), true);
});

test('включили звук кнопкой — сразу пробный звон', async () => {
  const { sound, touch, oscillators } = loadSound({ stored: '0' });
  touch();
  sound.set(true);
  await new Promise((done) => setTimeout(done, 0));
  assert.equal(oscillators(), 8);
});

test('выключенный звук молчит и запоминается на устройстве', () => {
  const first = loadSound();
  first.touch();
  first.sound.set(false);
  assert.equal(first.sound.coin('+500 ₽'), false);
  assert.equal(first.store.get('buddySound'), '0');
  assert.equal(first.button.attrs['aria-pressed'], 'false');
  const again = loadSound({ stored: '0' });
  again.touch();
  assert.equal(again.sound.on, false);
  assert.equal(again.sound.fanfare(), false);
});

test('нажатие на мигающую кнопку разрешает звук, а не выключает его, и сразу звенит пробная монета', async () => {
  const { sound, touch, button, oscillators } = loadSound();
  touch(button);                                           // касание кнопки сначала доходит до страницы…
  button.handlers.click();                                 // …потом нажатие самой кнопки
  await new Promise((done) => setTimeout(done, 0));
  assert.equal(sound.on, true);
  assert.equal(oscillators(), 8);                          // пробный звон — двойной удар
  touch(button);
  button.handlers.click();                                 // следующее нажатие — уже выключает
  assert.equal(sound.on, false);
});

test('если звук разрешили касанием страницы, первое нажатие на кнопку его выключает', () => {
  const { sound, touch, button } = loadSound();
  touch();                                                 // коснулись страницы, не кнопки
  button.handlers.click();
  assert.equal(sound.on, false);
});

test('в фоне звука нет', () => {
  const { sound, touch, document } = loadSound();
  touch();
  document.hidden = true;
  assert.equal(sound.coin('+500 ₽'), false);
  assert.equal(sound.fanfare(), false);
});

test('сумма из подписи кометы', () => {
  const { sound } = loadSound();
  assert.equal(sound.amountOf('+1 215 ₽'), 1215);
  assert.equal(sound.amountOf(''), 0);
});
