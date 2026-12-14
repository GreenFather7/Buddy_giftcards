/* Кометы «потоком» на живом экране:
   — «Звездопад за день»: по кнопке оплаты дня пролетают к глобусу в ускоренном времени,
     а счётчик выручки набирается с нуля до итога (оплаты дня — api/replay);
   — пропущенные оплаты: при открытии страницы прилетает всё, что пришло, пока её не открывали
     (какие оплаты пропущены, решает app.js). */
(() => {
  'use strict';

  // ---------- настройки: звездопад за день ----------
  const MIN_MS = 12000;              // повтор не короче — даже если оплат мало
  const MAX_MS = 45000;              // и не длиннее — даже если их сотни
  const SHOT_MS = 110;               // в среднем на одну комету
  const MAX_SHOTS = 900;             // больше комет не пускаем: соседние оплаты летят одной, с общей суммой
  const FINALE_MS = 3200;            // итог дня остаётся на экране
  // ---------- настройки: пропущенные оплаты ----------
  const MISSED_LEAD_MS = 600;        // пауза перед первой кометой: страница успевает появиться
  const MISSED_SHOT_MS = 450;        // между кометами, пока оплат немного (так подписана каждая)
  const MISSED_MIN_MS = 900;
  const MISSED_MAX_MS = 18000;       // всё пропущенное пролетает не дольше
  const MISSED_MAX_SHOTS = 400;
  const MISSED_FINALE_MS = 2600;     // итог пропущенного остаётся под счётчиком
  // ---------- общие ----------
  const LABEL_SLOT_MS = 420;         // сумму подписываем у одной кометы за такой отрезок — у самой крупной
  const MAX_PER_FRAME = 6;           // если кадр опоздал, не выпускаем всё накопившееся разом
  const PAINT_MS = 160;              // счётчик и подписи обновляются не на каждом кадре
  const NOTE_MS = 3600;              // сколько висит сообщение на кнопке
  const DAY_SECONDS = 86400;
  const IDLE = { icon: '▶', text: 'Звездопад за день' };
  const BUSY = { icon: '■', text: 'Остановить' };

  const NF = new Intl.NumberFormat('ru-RU');
  const money = (n) => NF.format(Math.round(n || 0)) + ' ₽';
  const two = (n) => String(n).padStart(2, '0');
  function plural(n, one, few, many) {
    const d = n % 10, h = n % 100;
    if (d === 1 && h !== 11) return one;
    return d >= 2 && d <= 4 && (h < 12 || h > 14) ? few : many;
  }

  let ui = null, run = null, noteTimer = 0, loading = false;

  // ---------- расчёт ----------
  /** Делит оплаты на кометы: не больше limit комет, соседние оплаты летят одной. */
  function groupsOf(orders, limit) {
    const size = Math.max(1, Math.ceil(orders.length / limit));
    return Array.from({ length: Math.ceil(orders.length / size) }, (unused, i) => orders.slice(i * size, (i + 1) * size));
  }
  const sumOf = (group, pick) => group.reduce((acc, order) => acc + pick(order), 0);

  /** Кометы по порядку: счётчик нарастает, сумма подписана только у самой крупной кометы каждого отрезка времени.
   *  @param {{at: number, rub: number, add: number, n: number}[]} items  at — мс от начала; add — на сколько растёт счётчик; n — оплат в комете
   *  @param {number} base  с чего счётчик начинает */
  function shotsOf(items, base) {
    const biggest = new Map();       // отрезок времени → номер самой крупной кометы в нём
    items.forEach((item, index) => {
      const slot = Math.floor(item.at / LABEL_SLOT_MS), top = biggest.get(slot);
      if (top == null || item.rub > items[top].rub) biggest.set(slot, index);
    });
    const labelled = new Set(biggest.values());
    let sum = base, count = 0;
    return items.map((item, index) => {
      sum += item.add;
      count += item.n;
      return { at: item.at, rub: item.rub, sum, count, labelled: labelled.has(index) };
    });
  }

  /** Раскладывает оплаты дня по времени повтора.
   *  @param {{orders: number[][], until: number}} day  orders — [секунда от начала суток, ₽] по порядку; until — конец дня, секунд
   *  @returns {{duration: number, until: number, base: number, total: number, count: number, shots: object[]}} */
  function plan(day) {
    const orders = day.orders || [];
    const groups = groupsOf(orders, MAX_SHOTS);
    const duration = Math.min(MAX_MS, Math.max(MIN_MS, groups.length * SHOT_MS));
    const until = Math.max(1, day.until || DAY_SECONDS);
    const shots = shotsOf(groups.map((group) => {
      const rub = sumOf(group, (order) => order[1]);
      return { at: Math.min(1, Math.max(0, group[group.length - 1][0] / until)) * duration, rub, add: rub, n: group.length };
    }), 0);
    return { duration, until, base: 0, total: shots.length ? shots[shots.length - 1].sum : 0, count: orders.length, shots };
  }

  /** Раскладывает пропущенные оплаты: летят подряд через равные промежутки, счётчик дня растёт только на сегодняшние.
   *  @param {{orders: number[][], today: number}} data  orders — [₽, входит ли в сегодня (1/0)] по порядку; today — выручка сегодня, ₽
   *  @returns {{duration: number, base: number, total: number, count: number, shots: object[]}} */
  function planMissed(data) {
    const orders = data.orders || [];
    const groups = groupsOf(orders, MISSED_MAX_SHOTS);
    const flight = Math.min(MISSED_MAX_MS, Math.max(MISSED_MIN_MS, groups.length * MISSED_SHOT_MS));
    const base = Math.max(0, (data.today || 0) - sumOf(orders, (order) => (order[1] ? order[0] : 0)));
    const shots = shotsOf(groups.map((group, index) => ({
      at: MISSED_LEAD_MS + (index / groups.length) * flight,
      rub: sumOf(group, (order) => order[0]),
      add: sumOf(group, (order) => (order[1] ? order[0] : 0)),
      n: group.length,
    })), base);
    return { duration: MISSED_LEAD_MS + flight, base, total: sumOf(orders, (order) => order[0]), count: orders.length, shots };
  }

  /** Который час дня показывает повтор через ms миллисекунд после начала. */
  function clockAt(planned, ms) {
    const minutes = Math.floor(Math.min(1, Math.max(0, ms / planned.duration)) * planned.until / 60);
    return two(Math.floor(minutes / 60)) + ':' + two(minutes % 60);
  }

  const shotText = (shot) => (shot.labelled ? '+' + money(shot.rub) : '');

  /** Строка под счётчиком, пока прилетают пропущенные оплаты. @param {object} planned @param {?object} last последняя вылетевшая комета */
  function missedText(planned, last) {
    const flown = last ? last.count : 0, all = planned.count;
    const counted = flown < all
      ? NF.format(flown) + ' из ' + NF.format(all) + ' ' + plural(all, 'оплаты', 'оплат', 'оплат')      // «2 из 3 оплат», «0 из 1 оплаты»
      : NF.format(all) + ' ' + plural(all, 'оплата', 'оплаты', 'оплат');
    return 'Пока вас не было: ' + counted + ' · +' + money(planned.total);
  }

  // ---------- что уже видели на этом устройстве ----------
  const STAMP = /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/;

  /** Отметка «досмотрели до сюда» по ленте (она идёт от самых свежих): время, когда статистика заметила
   *  последнюю оплату, и номера оплат этой же секунды. @returns {?{at: string, ids: string[]}} */
  function markOf(feed) {
    const at = feed.length ? feed[0].seen : null;
    return at ? { at, ids: feed.filter((order) => order.seen === at).map((order) => String(order.id)) } : null;
  }

  /** Отметка из памяти устройства. Если её нет или она испорчена — начало сегодняшнего дня: не видели ничего за сегодня.
   *  @param {?string} text запись из памяти @param {string} now время бота, ГГГГ-ММ-ДД ЧЧ:ММ:СС */
  function readMark(text, now) {
    try {
      const mark = JSON.parse(text || 'null');
      if (mark && STAMP.test(mark.at) && Array.isArray(mark.ids)) return { at: mark.at, ids: mark.ids.map(String) };
    } catch (err) { /* запись испорчена — считаем как при первом открытии */ }
    return { at: now.slice(0, 10) + ' 00:00:00', ids: [] };
  }

  /** Оплату ещё не видели, если статистика заметила её позже отметки — или в ту же секунду, но номер другой. */
  function isUnseen(mark, order) {
    return !!order.seen && (order.seen > mark.at || (order.seen === mark.at && !mark.ids.includes(String(order.id))));
  }

  // ---------- показ ----------
  function setButton(state, text) {
    ui.icon.textContent = state.icon;
    ui.text.textContent = text || state.text;
  }

  /** Сообщение для экранного диктора: подписи под счётчиком меняются слишком часто, чтобы читать их все. */
  function announce(text) {
    if (ui.status) ui.status.textContent = text;
  }

  function note(text) {
    setButton(IDLE, text);
    announce(text);
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => { if (!run) setButton(IDLE); }, NOTE_MS);
  }

  function paint(now) {
    const planned = run.plan, elapsed = now - run.at, last = run.next ? planned.shots[run.next - 1] : null;
    ui.odometer(ui.hero, last ? last.sum : planned.base);
    if (run.missed) { ui.sub.textContent = missedText(planned, last); return; }
    ui.label.textContent = elapsed >= planned.duration ? 'Итог ' + run.title : 'Звездопад ' + run.title + ' · ' + clockAt(planned, elapsed);
    ui.sub.textContent = 'Оплат: ' + NF.format(last ? last.count : 0) + ' из ' + NF.format(planned.count);
  }

  function tick(now) {
    if (!run) return;
    const planned = run.plan, elapsed = now - run.at;
    let fired = 0;
    while (run.next < planned.shots.length && planned.shots[run.next].at <= elapsed) {
      if (fired < MAX_PER_FRAME) ui.shoot(shotText(planned.shots[run.next]));
      fired += 1;
      run.next += 1;
    }
    if (now - run.painted >= PAINT_MS) {
      run.painted = now;
      paint(now);
    }
    if (elapsed >= planned.duration + (run.missed ? MISSED_FINALE_MS : FINALE_MS)) { stop(); return; }
    run.raf = requestAnimationFrame(tick);
  }

  function begin(planned, extra) {
    stop();
    clearTimeout(noteTimer);
    run = { plan: planned, at: performance.now(), next: 0, painted: 0, raf: 0, ...extra };
    run.raf = requestAnimationFrame(tick);
  }

  function start(day) {
    const planned = plan(day), title = day.today ? 'за сегодня' : 'за вчера';
    begin(planned, { title });
    ui.button.classList.add('on');
    setButton(BUSY);
    announce('Звездопад ' + title + ': ' + NF.format(planned.count) + ' ' + plural(planned.count, 'оплата', 'оплаты', 'оплат') + ' на ' + money(planned.total));
  }

  /** Показывает оплаты, пришедшие, пока страницу не открывали. Звездопад за день, если он идёт, не прерывает.
   *  @param {{orders: number[][], today: number}} data  как у planMissed
   *  @param {function()} [onEnd]  вызывается, когда показ закончился или его прервали
   *  @returns {boolean} начался ли показ */
  function missed(data, onEnd) {
    if (!ui || run || !(data.orders || []).length) return false;
    const planned = planMissed(data);
    begin(planned, { missed: true, onEnd });
    announce(missedText(planned, planned.shots[planned.shots.length - 1]));
    return true;
  }

  /** Останавливает показ и возвращает на экран настоящие цифры. */
  function stop() {
    if (!run) return;
    const ended = run.onEnd;
    cancelAnimationFrame(run.raf);
    run = null;
    ui.label.textContent = ui.labelText;
    ui.button.classList.remove('on');
    setButton(IDLE);
    ui.restore();
    if (ended) ended();
  }

  async function toggle() {
    if (loading) return;
    if (run && !run.missed) { stop(); return; }              // пропущенные оплаты кнопка не «останавливает», а сменяет звездопадом
    loading = true;                                           // кнопку не выключаем: выключенная теряет фокус клавиатуры
    ui.button.setAttribute('aria-disabled', 'true');
    try {
      const day = await ui.load();
      if (document.hidden) return;                            // пока грузили, со страницы ушли: в фоне показ не идёт
      if (day && day.orders && day.orders.length) start(day);
      else note('Оплат за сегодня и вчера нет');
    } catch (err) {
      note('Не получилось загрузить — нажмите ещё раз');
    } finally {
      loading = false;
      ui.button.removeAttribute('aria-disabled');
    }
  }

  /** @param {{button: HTMLElement, icon: HTMLElement, text: HTMLElement, label: HTMLElement, sub: HTMLElement, hero: HTMLElement,
   *           status: ?HTMLElement, load: function(): Promise<object>, shoot: function(string), odometer: function(HTMLElement, number), restore: function()}} nodes */
  function mount(nodes) {
    ui = { ...nodes, labelText: nodes.label.textContent };
    setButton(IDLE);
    ui.button.hidden = false;
    ui.button.addEventListener('click', toggle);
    document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
  }

  window.BuddyReplay = {
    mount, stop, missed, plan, planMissed, clockAt, shotText, missedText, markOf, readMark, isUnseen,
    get running() { return !!run; },
  };
})();
