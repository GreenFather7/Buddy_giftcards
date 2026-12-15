/* Звук живого экрана: звон монеты, когда комета оплаты долетает до глобуса, тихие щелчки барабанов,
   когда растёт счётчик, и россыпь монет на круглой сумме.

   Звук собирается прямо в браузере (Web Audio), файлов нет. Браузеры разрешают звук только после
   касания страницы: до него кнопка звука мигает, первое нажатие где угодно его включает.
   Включён ли звук, помнит само устройство (по умолчанию — включён). */
(() => {
  'use strict';

  const KEY = 'buddySound';
  const VOLUME = 0.8;
  const COIN_GAP_MS = 90;            // чаще — монеты сливаются в шум (звездопад шлёт до 6 комет за кадр)
  const DENSE_MS = 300;              // монеты гуще этого звучат тише
  const ROLL_GAP_MS = 650;           // прокрутка счётчика не чаще: во время звездопада он меняется постоянно
  const TICKS = [0, 50, 105, 170, 245, 335, 440];          // мс: щелчки барабанов, к концу реже
  const BIG_RUB = 2000;              // от этой суммы монета звенит дважды, второй раз — выше
  const FANFARE_COINS = 16;
  const FANFARE_MS = 1700;
  // Металлический звон: призвуки колокольчика [во сколько раз выше основного, громкость, сколько звучит, с].
  const PARTIALS = [[1, 1, 0.55], [2.41, 0.42, 0.34], [3.93, 0.24, 0.22], [5.62, 0.12, 0.14]];

  let ctx = null, master = null, noise = null, ui = null;
  let on = true, lastCoin = -1e9, lastRoll = -1e9, pressLocked = false;
  const clock = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

  /** «+1 215 ₽» → 1215 */
  const amountOf = (text) => Number(String(text || '').replace(/[^\d]/g, '')) || 0;

  // ---------- звуки ----------
  function voice(when, freq, peak, length) {
    const osc = ctx.createOscillator(), gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(freq, when);
    gain.gain.setValueAtTime(0.0001, when);
    gain.gain.exponentialRampToValueAtTime(Math.max(0.0002, peak), when + 0.004);
    gain.gain.exponentialRampToValueAtTime(0.0001, when + length);
    osc.connect(gain);
    gain.connect(master);
    osc.start(when);
    osc.stop(when + length + 0.03);
  }

  /** Короткий шорох касания: белый шум через высокий фильтр. */
  function click(when, peak, length, low) {
    if (!noise) {
      noise = ctx.createBuffer(1, Math.round(ctx.sampleRate * 0.05), ctx.sampleRate);
      const data = noise.getChannelData(0);
      for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
    }
    const src = ctx.createBufferSource(), filter = ctx.createBiquadFilter(), gain = ctx.createGain();
    src.buffer = noise;
    filter.type = 'highpass';
    filter.frequency.setValueAtTime(low, when);
    gain.gain.setValueAtTime(peak, when);
    gain.gain.exponentialRampToValueAtTime(0.0001, when + length);
    src.connect(filter);
    filter.connect(gain);
    gain.connect(master);
    src.start(when);
    src.stop(when + length + 0.02);
  }

  function strike(when, pitch, loud) {
    for (const [mul, amp, length] of PARTIALS) voice(when, pitch * mul, amp * loud * 0.32, length);
    click(when, loud * 0.12, 0.025, 3500);
  }

  function ready() {
    return on && ctx && ctx.state === 'running' && !(typeof document !== 'undefined' && document.hidden);
  }

  /** Монета на оплату. @param {string} text подпись кометы («+1 215 ₽»): крупная оплата звенит дважды */
  function coin(text) {
    const now = clock();
    if (!ready() || now - lastCoin < COIN_GAP_MS) return false;
    const loud = now - lastCoin < DENSE_MS ? 0.55 : 1;
    lastCoin = now;
    const when = ctx.currentTime + 0.01, pitch = 1250 + Math.random() * 420;
    strike(when, pitch, loud);
    if (amountOf(text) >= BIG_RUB) strike(when + 0.085, pitch * 1.335, loud * 0.8);
    return true;
  }

  /** Барабаны счётчика провернулись: несколько тихих щелчков, к концу реже. */
  function roll() {
    const now = clock();
    if (!ready() || now - lastRoll < ROLL_GAP_MS) return false;
    lastRoll = now;
    const start = ctx.currentTime + 0.02;
    TICKS.forEach((ms, i) => click(start + ms / 1000, 0.07 * (1 - i / (TICKS.length + 1)), 0.012, 2200));
    return true;
  }

  /** Круглая сумма: россыпь монет. */
  function fanfare() {
    if (!ready()) return false;
    const start = ctx.currentTime + 0.05;
    for (let i = 0; i < FANFARE_COINS; i++) {
      const at = start + (FANFARE_MS / 1000) * Math.pow(i / FANFARE_COINS, 1.3) + Math.random() * 0.04;
      strike(at, 1000 + Math.random() * 900, 0.85 - i * 0.03);
    }
    lastCoin = clock();
    return true;
  }

  // ---------- включение ----------
  function makeContext() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return false;
    ctx = new Ctx();
    master = ctx.createGain();
    master.gain.value = VOLUME;
    master.connect(ctx.destination);
    return true;
  }

  /** Касание страницы: браузер разрешает звук. На iPhone нужен ещё беззвучный отрезок именно в этот момент. */
  function unlock() {
    if (!on) return;
    if (!ctx && !makeContext()) return;
    const blank = ctx.createBufferSource();
    blank.buffer = ctx.createBuffer(1, 1, ctx.sampleRate);
    blank.connect(ctx.destination);
    blank.start(0);
    const resumed = ctx.state === 'running' ? null : ctx.resume();
    if (resumed && resumed.then) resumed.then(paint, paint); else paint();
  }

  function paint() {
    if (!ui) return;
    const locked = on && !(ctx && ctx.state === 'running');
    ui.setAttribute('aria-pressed', String(on));
    ui.classList.toggle('locked', locked);
    ui.title = !on ? 'Звук выключен — нажмите, чтобы включить'
      : locked ? 'Звук включён — нажмите в любом месте страницы, и браузер его разрешит'
        : 'Звук оплат включён — нажмите, чтобы выключить';
    ui.setAttribute('aria-label', on ? 'Выключить звук оплат' : 'Включить звук оплат');
  }

  function set(value) {
    on = !!value;
    try { localStorage.setItem(KEY, on ? '1' : '0'); } catch (err) { /* без памяти звук просто включён до перезагрузки */ }
    if (on) unlock(); else if (ctx && ctx.state === 'running') ctx.suspend();
    paint();
  }

  // Касание где угодно разрешает звук. Если звук ждал разрешения, нажатие на саму кнопку его только разрешает,
  // а не выключает (иначе первое касание кнопки выключило бы звук, который человек как раз хотел услышать).
  function onPress(event) {
    const onButton = !!(ui && event && event.target && ui.contains(event.target));
    pressLocked = onButton && on && !(ctx && ctx.state === 'running');
    unlock();
  }
  function onButton() {
    if (pressLocked) { pressLocked = false; paint(); return; }
    set(!on);
  }

  /** @param {?HTMLElement} button кнопка звука в шапке */
  function mount(button) {
    try { on = localStorage.getItem(KEY) !== '0'; } catch (err) { on = true; }
    ui = button;
    if (ui) ui.addEventListener('click', onButton);
    for (const type of ['pointerdown', 'keydown']) document.addEventListener(type, onPress, { capture: true, passive: true });
    document.addEventListener('touchend', unlock, { capture: true, passive: true });   // iPhone разрешает звук по отпусканию пальца
    paint();
  }

  window.BuddySound = { mount, coin, roll, fanfare, set, amountOf, get on() { return on; } };
})();
