/* Buddy — статистика. Страница без сторонних библиотек.
   Все подписи из данных вставляются как текст (textContent), не как HTML. */
(() => {
  'use strict';

  // ---------- маленькие помощники ----------
  const $ = (id) => document.getElementById(id);
  const SVGNS = 'http://www.w3.org/2000/svg';

  function h(tag, props, ...kids) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value == null || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : value);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) node.append(kid);
    return node;
  }

  function s(tag, attrs, ...kids) {
    const node = document.createElementNS(SVGNS, tag);
    for (const [key, value] of Object.entries(attrs || {})) if (value != null) node.setAttribute(key, value);
    for (const kid of kids) if (kid != null) node.append(kid);
    return node;
  }

  // ---------- числа ----------
  const NF = new Intl.NumberFormat('ru-RU');
  const NF1 = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 });
  const NF2 = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });
  const int = (n) => NF.format(Math.round(n || 0));
  const rub = (n) => int(n) + ' ₽';

  function short(n) {
    const a = Math.abs(n || 0);
    if (a >= 1e9) return NF2.format(n / 1e9) + ' млрд';
    if (a >= 1e6) return (a >= 1e8 ? NF1 : NF2).format(n / 1e6) + ' млн';
    if (a >= 1e5) return NF.format(Math.round(n / 1e3)) + ' тыс.';
    if (a >= 1e4) return NF1.format(n / 1e3) + ' тыс.';
    return int(n);
  }
  // Подписи оси: все полностью (до 10 000) или все сокращённо — один стиль на ось.
  function axisText(v, max) {
    if (!v) return '0';
    if (max < 1e4) return int(v);
    if (max >= 1e6) return NF2.format(v / 1e6) + ' млн';
    return NF1.format(v / 1e3) + ' тыс.';
  }
  const shortRub = (n) => (Math.abs(n || 0) >= 1e6 ? short(n) : int(n)) + ' ₽';
  const pct = (x, digits = 1) => (x == null ? '—'
    : new Intl.NumberFormat('ru-RU', { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(x * 100) + '%');

  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100, b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b === 1) return one;
    if (b >= 2 && b <= 4) return few;
    return many;
  }

  // ---------- время (строки времени сервера, считаем как UTC, чтобы не съехали часы) ----------
  const MON = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
  const MONTHS = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
  const WD = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];
  const ts = (str) => new Date(Date.UTC(+str.slice(0, 4), +str.slice(5, 7) - 1, +(str.slice(8, 10) || 1),
    +(str.slice(11, 13) || 0), +(str.slice(14, 16) || 0), +(str.slice(17, 19) || 0)));
  const iso = (d) => d.toISOString().slice(0, 19).replace('T', ' ');
  const day0 = (d) => new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  const plusDays = (d, n) => new Date(d.getTime() + n * 864e5);
  const two = (n) => String(n).padStart(2, '0');
  const hm = (d) => two(d.getUTCHours()) + ':' + two(d.getUTCMinutes());
  const dm = (d) => d.getUTCDate() + ' ' + MON[d.getUTCMonth()];
  const dmy = (d) => dm(d) + ' ' + d.getUTCFullYear();

  function rangeText(from, to) {
    const a = ts(from), b = ts(to), last = new Date(b.getTime() - 1000);
    const wholeDays = hm(a) === '00:00' && hm(b) === '00:00';
    if (day0(a).getTime() === day0(last).getTime()) {
      return wholeDays ? dmy(a) : dmy(a) + ', ' + hm(a) + '–' + hm(b);
    }
    if (a.getUTCFullYear() === last.getUTCFullYear()) return dm(a) + ' – ' + dmy(last);
    return dmy(a) + ' – ' + dmy(last);
  }

  function whenText(str, withSeconds) {
    if (!str) return '—';
    const d = ts(str), today = day0(ts(S.now));
    const time = hm(d) + (withSeconds ? ':' + two(d.getUTCSeconds()) : '');
    const diff = Math.round((today - day0(d)) / 864e5);
    if (diff === 0) return time;
    if (diff === 1) return 'вчера ' + time;
    return (d.getUTCFullYear() === today.getUTCFullYear() ? dm(d) : dmy(d)) + ', ' + time;
  }
  const dateText = (str) => (str ? dmy(ts(str)) : '—');

  // ---------- состояние ----------
  const PRESETS = [['today', 'Сегодня'], ['yesterday', 'Вчера'], ['7d', '7 дней'], ['30d', '30 дней'], ['year', 'Год'], ['all', 'Всё время']];
  const GRAINS = [['hour', 'Часы', 'часам', 'предыдущему часу'], ['day', 'Дни', 'дням', 'предыдущему дню'],
    ['week', 'Недели', 'неделям', 'предыдущей неделе'], ['month', 'Месяцы', 'месяцам', 'предыдущему месяцу']];
  const AGAINST = [['day', 'К прошлому дню'], ['week', 'К дню недели']];   // с чем сравнивать дни на графике
  const AGAINST_KEY = 'chartAgainst';
  const BYS = [['product', 'Товары'], ['bot', 'Боты'], ['channel', 'Где покупают'], ['method', 'Чем платят'], ['label', 'Откуда пришли']];
  const CONV_BYS = ['product', 'bot', 'channel'];             // по этим разрезам известны попытки покупки
  const MAIN_BOT = 'stars';
  const METRICS = {
    rub: { label: 'Выручка', full: rub, axis: axisText },
    profit: { label: 'Прибыль', full: rub, axis: axisText },
    orders: { label: 'Оплаты', full: int, axis: axisText, whole: true },
    buyers: { label: 'Покупатели', full: int, axis: axisText, whole: true },
    new_users: { label: 'Новые пользователи', full: int, axis: axisText, whole: true },
    // Конверсия — по людям: из тех, кто смотрел цену (открывал экран оплаты), сколько купили.
    conv: { label: 'Купили из смотревших', full: (v) => pct(v / 100), axis: (v) => NF1.format(v) + '%', percent: true },
    left: { label: 'Смотрели и ушли', full: int, axis: axisText, whole: true },
  };
  // Для «ушли» рост — плохо: стрелка вверх красная, вниз — зелёная.
  const worseUp = (d) => (d && d.dir !== 'flat' ? { ...d, dir: d.dir === 'up' ? 'down' : 'up' } : d);

  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const S = {
    meta: { labels: {}, gifts: {} }, now: null, first: null, version: null, reloadAt: 0, live: null,
    trail: [{ preset: '30d' }], filter: null,
    metric: 'rub', grain: 'auto', view: 'chart', against: 'day', by: 'product', bsort: 'rub',
    tab: 'buyers', sort: 'rub', dir: 'desc', q: '', rows: [], total: 0,
    ov: null, bd: null, week: null, seq: 0, feedIds: null, away: true, hold: false, catching: false, mark: null, caught: new Set(), touch: null, sessionOk: false, metaOk: false, pending: null, aiAt: 0, wbAt: 0, projAt: 0, aiOn: false, projOn: false,
    projSeen: null,                                          // оплаты проектов, уже прилетевшие кометой (null — ещё не загружали)
    projRows: null,                                          // оплаты проектов, уже стоявшие в ленте (null — лента ещё пуста)
    tilePrev: {}, tilesKey: null, chartKey: null, breakKey: null,
  };

  function resolve(p) {
    if (!p.preset) return p;
    const d0 = day0(ts(S.now)), d1 = plusDays(d0, 1);
    let a = d0, b = d1;
    if (p.preset === 'yesterday') { a = plusDays(d0, -1); b = d0; }
    if (p.preset === '7d') a = plusDays(d0, -6);
    if (p.preset === '30d') a = plusDays(d0, -29);
    if (p.preset === 'year') a = plusDays(d0, -364);
    if (p.preset === 'all') a = ts(S.first + ' 00:00:00');
    return { preset: p.preset, from: iso(a), to: iso(b), title: PRESETS.find((x) => x[0] === p.preset)[1] };
  }
  const period = () => resolve(S.trail[S.trail.length - 1]);

  const dimLabel = (dim, key) => (key == null ? '—' : ((S.meta.labels[dim] || {})[key] || String(key)));

  // Где куплено: канал, а у заказов Gram-бота и Steam-бота — ещё и сам бот.
  const whereText = (o) => dimLabel('channel', o.channel) + (o.bot && o.bot !== MAIN_BOT ? ' · ' + dimLabel('bot', o.bot) : '');

  // Какой подарок подарили — значок из каталога бота (💝, 🧸, 🌹…). Подарка нет в каталоге — пусто.
  const giftOf = (o) => (o.product === 'gift' && S.meta.gifts[o.qty]) || '';

  /** Что купили. short — для строк, где подарок уже нарисован в значке слева: без повтора значка. */
  function orderTitle(o, short) {
    if (o.title) return o.title;
    const q = o.qty;
    if (o.product === 'stars') return int(q) + ' ' + plural(q, 'звезда', 'звезды', 'звёзд') + (o.self === 0 ? ' · другу' : '');
    if (o.product === 'premium') return 'Premium на ' + q + ' мес.' + (o.self === 0 ? ' · другу' : '');
    if (o.product === 'topup') return o.bot === 'gram' ? int(q) + ' Gram' : 'Gram · ' + q + ' TON';
    if (o.product === 'gift') return short ? 'Подарок' : ('Подарок ' + giftOf(o)).trim();
    return dimLabel('product', o.product);
  }

  // ---------- сеть ----------
  // Адреса относительные: страница работает и в корне сайта, и в подпапке (например /stats/).
  async function get(path, params, signal) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) if (value != null && value !== '') query.set(key, value);
    const tail = query.toString();
    const resp = await fetch('api/' + path + (tail ? '?' + tail : ''), { headers: { Accept: 'application/json' }, signal });
    if (resp.status === 401) showLogin();
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    return resp.json();
  }
  const scope = () => {
    const p = period();
    return { from: p.from, to: p.to, dim: S.filter && S.filter.dim, val: S.filter && S.filter.val };
  };

  // ---------- телефон: разделы переключаются нижним меню ----------
  const phone = matchMedia('(max-width: 640px)');
  const isPhone = () => phone.matches;

  let enterTimer = 0;
  function playEnter() {
    const app = $('app');
    app.classList.remove('enter');
    void app.offsetWidth;
    app.classList.add('enter');
    clearTimeout(enterTimer);
    enterTimer = setTimeout(() => app.classList.remove('enter'), 1200);
  }

  function setView(view) {
    const same = document.body.dataset.view === view;
    document.body.dataset.view = view;
    if (!same) playEnter();
    for (const b of $('tabbar').querySelectorAll('button')) b.setAttribute('aria-pressed', String(b.dataset.view === view));
    hideTip();
    window.scrollTo({ top: 0, behavior: same ? 'smooth' : 'auto' });
    // Пока раздел скрыт, у графика нет ширины — рисуем его заново, когда он на экране.
    if (!same && view === 'trend' && S.ov) { S.chartKey = null; S.tilesKey = null; renderTiles(); renderChart(); }
    if (!same && view === 'split' && S.bd) { S.breakKey = null; renderBreakdown(); }
    if (!same && view === 'ai') Projects.refresh();          // страница проекта грузится, когда её открыли
  }

  // ---------- кнопка «Назад»: закрывает карточку и возвращает из открытого периода ----------
  const navIndex = () => (history.state && history.state.n) || 0;
  function pushNav(drawer) {
    history.pushState({ n: navIndex() + 1, trail: S.trail, drawer: !!drawer }, '');
  }
  // Подняться на несколько уровней вверх (и, если нужно, сразу выбрать другой период).
  function goUp(levels, trail) {
    if (levels > 0 && navIndex() >= levels) { S.pending = trail; history.go(-levels); return; }
    S.trail = trail;
    S.grain = 'auto';
    reload();
  }

  // ---------- изменение к прошлому периоду ----------
  function delta(cur, prev, kind) {
    if (cur == null || prev == null) return null;
    if (kind === 'pp') {
      const d = (cur - prev) * 100;
      if (Math.abs(d) < 0.05) return { dir: 'flat', text: '≈ как было' };
      return { dir: d > 0 ? 'up' : 'down', text: (d > 0 ? '▲ +' : '▼ −') + NF1.format(Math.abs(d)) + ' п. п.' };
    }
    if (!prev) return cur ? { dir: 'up', text: '▲ было 0' } : null;
    const r = (cur - prev) / Math.abs(prev) * 100;
    if (Math.abs(r) < 0.5) return { dir: 'flat', text: '≈ как было' };
    const size = Math.abs(r) >= 10 ? NF.format(Math.round(Math.abs(r))) : NF1.format(Math.abs(r));
    return { dir: r > 0 ? 'up' : 'down', text: (r > 0 ? '▲ +' : '▼ −') + size + '%' };
  }
  const deltaNode = (d, cls) => (d ? h('span', { class: 'delta ' + d.dir + (cls ? ' ' + cls : ''), text: d.text }) : null);

  // ---------- подсказка ----------
  const tip = $('tooltip');
  function showTip(nodes, x, y) {
    tip.replaceChildren(...nodes);
    tip.hidden = false;
    const w = tip.offsetWidth, hgt = tip.offsetHeight;
    let left = x + 14, top = y + 14;
    if (left + w > window.innerWidth - 8) left = x - w - 14;
    if (top + hgt > window.innerHeight - 8) top = y - hgt - 14;
    tip.style.left = Math.max(8, left) + 'px';
    tip.style.top = Math.max(8, top) + 'px';
  }
  const hideTip = () => { tip.hidden = true; };
  const ttRow = (name, value) => h('div', { class: 'tt-row' }, h('span', { text: name }), h('span', { text: value }));

  // ---------- столбики ----------
  const BAR_TOP = '#ffd27a', BAR_BOTTOM = '#e0861a';     // янтарь, как в style.css
  function niceScale(maxVal, whole) {
    if (!(maxVal > 0)) return { max: 1, ticks: [0] };
    let best = null;
    for (const parts of [3, 4, 5, 6]) {
      const raw = maxVal / parts, p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / p;
      let step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
      if (whole) step = Math.max(1, Math.round(step));
      const count = Math.ceil(maxVal / step - 1e-9), top = count * step;
      if (count > 6) continue;
      if (!best || top < best.top || (top === best.top && count < best.count)) best = { step, count, top };
    }
    const ticks = [];
    for (let i = 0; i <= best.count; i++) ticks.push(i * best.step);
    return { max: best.top, ticks };
  }

  function barPath(x, yEnd, w, yBase) {
    const dir = yEnd < yBase ? 1 : -1;                       // 1 — столбик вверх
    const r = Math.min(4, w / 2, Math.abs(yBase - yEnd));
    return 'M' + x + ',' + yBase + 'V' + (yEnd + dir * r) + 'Q' + x + ',' + yEnd + ' ' + (x + r) + ',' + yEnd +
      'H' + (x + w - r) + 'Q' + (x + w) + ',' + yEnd + ' ' + (x + w) + ',' + (yEnd + dir * r) + 'V' + yBase + 'Z';
  }

  /* items: [{value|null, partial, axis}], o: {height, axis(v), cap(v), whole, strip, stripTitle, against,
     stripFmt(v), tip(i) -> [nodes], pick(i), label, minLabel, line}
     against — с чем сравнить каждый столбик (числа или null); нет — с предыдущим столбиком
     line — уровень для сравнения: пунктир через весь график */
  function drawBars(host, items, o) {
    const n = items.length;
    const W = Math.max(300, Math.floor(host.clientWidth || 600));
    const m = { l: 56, r: 6, t: 22, b: 26 };
    const mainH = o.height || 230, stripGap = 44, stripH = o.strip ? 76 : 0;
    const H = m.t + mainH + m.b + (o.strip ? stripGap + stripH + 6 : 0);
    const root = s('svg', { viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'aria-label': o.label || '', class: o.animate ? 'anim' : null });
    const gid = 'grad-' + (host.id || 'chart');
    root.append(s('defs', {}, s('linearGradient', { id: gid, gradientUnits: 'userSpaceOnUse', x1: 0, x2: 0, y1: m.t, y2: m.t + mainH },
      s('stop', { offset: '0', 'stop-color': BAR_TOP }), s('stop', { offset: '1', 'stop-color': BAR_BOTTOM }))));
    const barsLayer = s('g', { class: 'bars' });
    const stagger = (el, i) => { if (o.animate) el.style.animationDelay = Math.round(i / Math.max(1, items.length) * 420) + 'ms'; };
    const pw = W - m.l - m.r, band = pw / Math.max(n, 1), bw = Math.max(1, Math.min(24, band - 2));
    const vals = items.map((it) => (it.value == null ? 0 : it.value));
    const scale = niceScale(Math.max(o.line || 0, ...vals), o.whole);
    const base = m.t + mainH;
    const y = (v) => base - (scale.max ? (v / scale.max) * mainH : 0);

    for (const t of scale.ticks) {
      root.append(s('line', { class: t === 0 ? 'baseline' : 'gridline', x1: m.l, x2: W - m.r, y1: y(t), y2: y(t) }));
      const label = s('text', { x: m.l - 8, y: y(t) + 4, 'text-anchor': 'end' });
      label.textContent = o.axis(t, scale.max);
      root.append(label);
    }

    // изменение к предыдущему столбику или к тому, что дали в against
    let deltas = null, half = 0, mid = 0, dMax = 0;
    if (o.strip) {
      deltas = o.against ? items.map((it, i) => (it.value == null || o.against[i] == null ? null : it.value - o.against[i]))
        : items.map((it, i) => (i === 0 || it.value == null || items[i - 1].value == null
          || it.partial || items[i - 1].partial ? null : it.value - items[i - 1].value));
      dMax = Math.max(0, ...deltas.map((d) => Math.abs(d || 0)));
      const top = base + m.b + stripGap;
      half = stripH / 2 - 2;
      mid = top + stripH / 2;
      const title = s('text', { class: 'strip-title', x: m.l, y: top - 16 });
      title.textContent = o.stripTitle;
      root.append(title);
      root.append(s('line', { class: 'baseline', x1: m.l, x2: W - m.r, y1: mid, y2: mid }));
      if (dMax > 0) {
        for (const [yy, text] of [[mid - half + 4, '+' + o.stripFmt(dMax)], [mid + 4, '0'], [mid + half + 4, '−' + o.stripFmt(dMax)]]) {
          const label = s('text', { x: m.l - 8, y: yy, 'text-anchor': 'end' });
          label.textContent = text;
          root.append(label);
        }
      }
    }

    root.append(barsLayer);
    const every = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(pw / (o.minLabel || 54)))));
    let best = -1;
    items.forEach((it, i) => { if (it.value != null && it.value > 0 && (best < 0 || it.value > items[best].value)) best = i; });

    items.forEach((it, i) => {
      const x0 = m.l + band * i, bx = x0 + (band - bw) / 2;
      const g = s('g');
      const hit = s('rect', { class: 'band' + (o.pick ? ' pick' : ''), x: x0, y: m.t - 14, width: band, height: H - m.t + 12 });
      g.append(hit);
      let barEl = null;
      if (it.value != null && it.value > 0) {
        const yTop = Math.min(y(it.value), base - 1.5);
        barEl = s('path', { class: 'bar' + (it.partial ? ' partial' : ''), d: barPath(bx, yTop, bw, base), fill: 'url(#' + gid + ')', 'pointer-events': 'none' });
        stagger(barEl, i);
        barsLayer.append(barEl);
      }
      if (deltas && deltas[i] != null && deltas[i] !== 0 && dMax > 0) {
        const len = Math.max(1.5, Math.abs(deltas[i]) / dMax * half);
        const yEnd = deltas[i] > 0 ? mid - len : mid + len;
        const strip = s('path', { class: deltas[i] > 0 ? 'up' : 'down', d: barPath(bx, yEnd, bw, mid), 'pointer-events': 'none' });
        stagger(strip, i);
        g.append(strip);
      }
      if (i % every === 0 && it.axis) {
        const label = s('text', { x: x0 + band / 2, y: base + 17, 'text-anchor': 'middle', 'pointer-events': 'none' });
        label.textContent = it.axis;
        g.append(label);
      }
      if (i === best && o.cap) {
        const capText = o.cap(it.value), halfText = capText.length * 3.7 + 4;
        const cx = Math.min(W - m.r - halfText, Math.max(m.l + halfText, x0 + band / 2));
        const cap = s('text', { class: 'cap', x: cx, y: Math.min(y(it.value), base - 1.5) - 6, 'text-anchor': 'middle', 'pointer-events': 'none' });
        cap.textContent = capText;
        g.append(cap);
      }
      const open = (ev) => {
        g.classList.add('hot');
        if (barEl) barEl.classList.add('hot');
        const box = hit.getBoundingClientRect();
        const px = ev && ev.clientX != null ? ev.clientX : box.left + box.width / 2;
        const py = ev && ev.clientY != null ? ev.clientY : box.top + 40;
        showTip(o.tip(i, deltas ? deltas[i] : null), px, py);
      };
      const close = () => { g.classList.remove('hot'); if (barEl) barEl.classList.remove('hot'); hideTip(); };
      hit.addEventListener('pointermove', open);
      hit.addEventListener('pointerleave', close);
      hit.addEventListener('pointerdown', (ev) => { hit.dataset.touch = ev.pointerType === 'touch' ? '1' : ''; });
      if (o.pick) {
        hit.addEventListener('click', (ev) => {
          // На телефоне первое касание показывает подсказку, второе — открывает период.
          if (hit.dataset.touch && S.touch !== host.id + ':' + i) { S.touch = host.id + ':' + i; open(ev); return; }
          S.touch = null;
          hideTip();
          o.pick(i);
        });
        if (n <= 62) {
          hit.setAttribute('tabindex', '0');
          hit.setAttribute('role', 'button');
          hit.setAttribute('aria-label', o.aria ? o.aria(i) : '');
          hit.addEventListener('focus', () => open(null));
          hit.addEventListener('blur', close);
          hit.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); hideTip(); o.pick(i); }
          });
        }
      }
      root.append(g);
    });
    if (o.line) root.append(s('line', { class: 'level', x1: m.l, x2: W - m.r, y1: y(o.line), y2: y(o.line), 'pointer-events': 'none' }));
    host.replaceChildren(root);
  }

  // ---------- счётчик и лента ----------
  function countUp(node, from, to, fmt) {
    if (from == null || from === to || reduceMotion.matches) { node.textContent = fmt(to); return; }
    const start = performance.now(), dur = 1100;
    const step = (t) => {
      const k = Math.min(1, (t - start) / dur), e = 1 - Math.pow(1 - k, 3);
      node.textContent = fmt(from + (to - from) * e);
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  // ---------- живой экран: счётчик дня, плитки, темп, лента ----------
  const Weekday = window.BuddyWeekday;                       // «в прошлый вторник» — в weekday.js
  const WeekCard = window.BuddyWeekCard;                     // блок «Дни недели» — в weekcard.js
  const Wall = window.BuddyWall;                             // глобус, кометы, монеты — в wall.js
  const Replay = window.BuddyReplay;                         // «звездопад за день» — в replay.js
  const Logos = window.BuddyLogos;                           // логотипы товаров — в logos.js
  const AI = window.BuddyAI;                                 // раздел smartAIbot — в ai.js
  const Winback = window.BuddyWinback;                       // раздел «Возвраты» — в winback.js
  const Projects = window.BuddyProjects;                     // вкладка «Проекты»: smartAIbot и BuddyVPN — в projects.js
  const Sound = window.BuddySound;                           // звон монет и щелчки счётчика — в sound.js
  const Partners = window.BuddyPartners;                     // вход партнёров по ссылке — в partners.js
  const Widget = window.BuddyWidget;                         // виджет для айфона — в widget.js
  const People = window.BuddyPeople;                         // аватарка, имя и чат покупателя — в people.js
  const Wallet = window.BuddyWallet;                         // баланс USDT в углу главного экрана — в wallet.js
  const AI_EVERY_MS = 60000;                                 // отчёт smartAIbot сервер обновляет раз в 5 минут
  const PROJ_EVERY_MS = 20000;                               // оплаты проектов сервер получает сразу, сводки — раз в 2 минуты
  const WB_EVERY_MS = 5 * 60000;                             // возвраты: выбор раз в день, итоги — с новыми оплатами
  const HEAT_SECONDS = 60;                                   // сколько остывает свежая строка (как --heat-time в style.css)
  const HEAT_HOT_SECONDS = 20;                               // первые секунды строка горит в полную силу

  function renderDay(day) {
    $('dayOrders').textContent = int(day.orders);
    $('dayAvg').textContent = rub(day.avg);
    $('dayProfit').textContent = rub(day.profit);
    $('dayProfitNote').textContent = day.margin == null ? '' : 'маржа ' + pct(day.margin);
    $('dayBuyers').textContent = int(day.buyers);
    $('dayBuyersNew').textContent = day.new_buyers == null ? '' : 'из них новых ' + int(day.new_buyers);
    $('dayUsers').textContent = day.new_users == null ? '—' : int(day.new_users);
    $('dayConv').textContent = day.conv != null ? pct(day.conv) : '—';
  }

  /** Общая выручка на главном экране: бот звёзд (с Gram и Steam) плюс проекты smartAIbot и VPN в рублях
   *  (их звёзды — по закупочной цене звезды; считает сервер). Без проектов — только бот звёзд. */
  function sums(live) {
    const pr = live.projects && live.projects.rub;
    const add = (mine, theirs) => (mine || []).map((v, i) => v + (Number(theirs && theirs[i]) || 0));
    // Тот же день прошлой недели; истории меньше недели — week: null.
    const week = live.week && live.week_same_time && {
      day: iso(plusDays(day0(ts(live.now)), -7)), before: live.week_same_time.rub + ((pr && pr.week_same) || 0),
      rub: live.week.rub + ((pr && pr.week) || 0), pace: live.pace && add(live.pace.week, pr && pr.pace && pr.pace.week),
    };
    if (!pr) {
      return { today: live.today.rub, before: live.yesterday_same_time.rub, yesterday: live.yesterday.rub,
        total: live.total.rub, pace: live.pace, week: week || null };
    }
    return {
      today: live.today.rub + pr.today, before: live.yesterday_same_time.rub + pr.yesterday_same,
      yesterday: live.yesterday.rub + pr.yesterday, total: live.total.rub + pr.total, week: week || null,
      pace: live.pace && pr.pace && { today: add(live.pace.today, pr.pace.today), yesterday: add(live.pace.yesterday, pr.pace.yesterday) },
    };
  }

  /** Строка под счётчиком: «▲ +12% вчера в это время 21 400 ₽», «▼ −8% в прошлый вторник в это время 25 900 ₽»
   *  или «▲ +5% обычно по вторникам в это время 20 100 ₽» (середина последних восьми вторников, считает сервер). */
  const againstLine = (now, before, when) => h('span', { class: 'vs' }, deltaNode(delta(now, before)),
    h('span', { text: before ? when + ' в это время ' + rub(before) : when + ' к этому часу оплат не было' }));

  /** Чья линия на графике темпа и сколько набрали за весь тот день. */
  const paceKey = (cls, name, sum) => h('span', { class: cls }, h('i'), name + ' ', h('b', { text: shortRub(sum) }));

  function renderHero(live) {
    const all = sums(live), total = live.total;
    const now = ts(live.now);
    if (!Replay.running && !S.hold) {                         // пока летят оплаты дня или пропущенные, большим счётчиком управляет Replay
      Wall.odometer($('heroNum'), all.today);
      $('today').replaceChildren(...[againstLine(all.today, all.before, 'вчера'),
        all.week && againstLine(all.today, all.week.before, Weekday.at(all.week.day)),
        live.usual && againstLine(all.today, live.usual.same, Weekday.usually(live.now))].filter(Boolean));
    }

    // Во время обновления страница может минуту говорить со старым сервером: плиток дня и темпа у него ещё нет.
    if (live.day) renderDay(live.day);
    $('paceNote').textContent = 'итог дня';
    $('paceLegend').replaceChildren(...[paceKey('key-prev', 'вчера', all.yesterday),
      all.week && paceKey('key-week', Weekday.name(all.week.day), all.week.rub)].filter(Boolean));
    if (all.pace) Wall.pace($('pace'), {
      today: all.pace.today, yesterday: all.pace.yesterday, week: all.week && all.week.pace, hour: (now - day0(now)) / 36e5,
      label: 'Выручка с начала дня: сегодня ' + rub(all.today) + ', вчера к этому часу ' + rub(all.before)
        + (all.week ? ', ' + Weekday.at(all.week.day) + ' к этому часу ' + rub(all.week.before) : ''),
    });
    $('total').replaceChildren('За всё время ', h('b', { text: shortRub(all.total) }),
      ' · ' + int(total.orders) + ' ' + plural(total.orders, 'оплата', 'оплаты', 'оплат'));
    Wall.watch({ day: live.now.slice(0, 10), today: all.today, yesterday: all.yesterday, total: all.total });
  }

  const profitText = (p) => (p >= 0 ? '+' : '−') + rub(Math.abs(p || 0));
  // Значок товара — плитка с логотипом (logos.js); цвет плитки задаёт style.css по data-logo.
  // У подарка вместо логотипа — сам подарок, который подарили; нет его в каталоге — коробка-логотип.
  function productIcon(o) {
    const present = giftOf(o);
    const kind = present ? 'present' : Logos.kind(o.product);
    const tile = h('span', { class: 'feed-ico', 'aria-hidden': 'true' },
      present ? h('span', { class: 'present', text: present }) : Logos.svg(kind));
    tile.dataset.logo = kind;
    return tile;
  }

  // Первая оплата покупателя во всех ботах — пометка «новый».
  const newBadge = (o) => (o.first ? h('span', { class: 'badge new', text: 'новый' }) : null);

  // Коротко, чтобы влезало: «сейчас», «5 мин», «14:20», «вчера 23:10».
  function agoText(age, when) {
    if (age < 60) return 'сейчас';
    if (age < 3600) return Math.floor(age / 60) + ' мин';
    return whenText(when);
  }

  // «Сколько назад» и свечение свежей оплаты — их обновляем в уже показанной строке, не пересоздавая её.
  function setRowTime(li, o, nowMs) {
    const when = o.seen || o.ts, age = Math.max(0, (nowMs - ts(when).getTime()) / 1000);
    const item = li.firstElementChild;
    const ago = li.agoNode || (li.agoNode = li.querySelector('.ago'));
    const text = agoText(age, when);
    if (ago.textContent !== text) ago.textContent = text;   // пишем в документ, только когда текст сменился
    const heat = age < HEAT_SECONDS ? (age < HEAT_HOT_SECONDS ? 'hot' : 'warm') : '';
    if ((item.dataset.heat || '') === heat) return;
    if (heat) {
      item.dataset.heat = heat;
      item.style.setProperty('--age', String(Math.round(age)));
    } else {
      delete item.dataset.heat;
      item.style.removeProperty('--age');
    }
  }

  // Строка ленты в две линии: большой круг — товар, на его правый край наложена маленькая аватарка покупателя —
  // по высоте ровно на линии с его именем; сверху — что купили и сумма, снизу — кто, «новый» и когда. Без рамок.
  // Нажатие на строку открывает карточку покупателя (кнопка на всю строку), на аватарку с именем — чат в Telegram.
  function feedRow(o, nowMs, fresh) {
    const title = orderTitle(o);
    const who = People.whoLink(o.who, o.user_id, false);      // аватарка — на круге товара, у имени только текст
    const badge = o.who ? People.avatar(o.who, o.user_id, 'badge') : null;
    const open = h('button', {
      class: 'feed-open', type: 'button', onclick: () => openUser(o.user_id, o.who),
      'aria-label': (o.first ? 'Новый покупатель ' : 'Покупатель ') + People.displayName(o.who, o.user_id) + ', ' + title
        + ', ' + rub(o.rub) + ', прибыль ' + rub(o.profit),
    });
    open.dataset.order = String(o.id);
    const item = h('div', { class: 'feed-item' },
      open,
      productIcon(o),
      badge,
      h('span', { class: 'feed-title', text: orderTitle(o, true) }),
      h('span', { class: 'feed-sum', text: rub(o.rub) }),
      h('span', { class: 'feed-sub' }, who, who ? h('span', { class: 'sep', text: '·' }) : null, newBadge(o), returnBadge(o),
        h('span', { class: 'ago' })));
    const li = h('li', { class: fresh ? 'fresh' : null }, item);
    li.dataset.order = String(o.id);
    setRowTime(li, o, nowMs);
    return li;
  }

  /** Купил сразу после нашего письма, скорее всего из-за него (winback.mark_returns), — пометка «↩ после рассылки» (какой и когда — в подсказке). */
  function returnBadge(o) {
    if (!o.wb) return null;
    return h('span', { class: 'feed-wb', text: '↩ после рассылки',
      title: 'Купил после сообщения «' + o.wb.title + '» от ' + whenText(o.wb.sent) });
  }

  // Строки ленты живут между обновлениями: уже показанная оплата не пересоздаётся, поэтому фото, аватарки и значки
  // не мигают. Пересоздаём строку, только если в ней что-то поменялось (например, узнали имя покупателя).
  const feedNodes = new Map();                                // номер оплаты → { li, sig }
  const rowSig = (o) => JSON.stringify([o.rub, o.profit, o.state, o.title, o.qty, o.product, o.project, o.amount, o.first, o.self,
    o.who ? [o.who.name, o.who.username] : null, o.wb ? o.wb.sent : null]);
  const FEED_SLIDE_MS = 520;
  const FEED_SLIDE_ROWS = 16;                                // плавно сдвигаем только верхние строки — их и видно
  let feedInView = true;                                     // верх ленты на экране (следит IntersectionObserver ниже)

  // ---------- лента листается до всех оплат за сегодня ----------
  // Живой экран присылает последние 30 оплат; остальные сегодняшние подгружаются страницами, когда долистали до конца.
  // В столбик (телефон, узкий экран) листается вся страница, на компьютере — сама лента справа.
  const stacked = matchMedia('(max-width: 1279px)');          // ширина, где лента идёт столбиком (style.css)
  const DAY_PAGE = 50;
  const NEAR_END_PX = 600;                                     // начинаем подгружать заранее, за столько до конца
  let dayMore = { day: null, rows: [], offset: 0, total: null, loading: false };

  function feedRowsToShow(feed) {
    const day = S.now.slice(0, 10);
    if (dayMore.day !== day) dayMore = { day, rows: [], offset: 0, total: null, loading: false };
    const ids = new Set(feed.map((o) => o.id));
    return feed.concat(dayMore.rows.filter((o) => !ids.has(o.id) && ids.add(o.id)));   // каждая оплата — один раз
  }

  function showFeedMore() {
    const more = $('feedMore');
    more.hidden = false;
    const done = dayMore.total != null && dayMore.offset >= dayMore.total;
    more.textContent = dayMore.loading ? 'Загружаю…' : done && dayMore.total ? 'Это все оплаты за сегодня' : '';
  }

  async function loadMoreToday() {
    if (!S.live || dayMore.loading) return;
    if (dayMore.total != null && dayMore.offset >= dayMore.total) return;
    const day = S.now.slice(0, 10), p = resolve({ preset: 'today' });
    dayMore = { ...dayMore, day, loading: true };
    showFeedMore();
    try {
      const data = await get('payments', { from: p.from, to: p.to, offset: dayMore.offset, limit: DAY_PAGE });
      if (dayMore.day !== day) return;                          // день сменился, пока грузили
      // Пока листали, пришли новые оплаты и сдвинули страницы — уже показанные строки не повторяем.
      const have = new Set(dayMore.rows.map((o) => o.id));
      const fresh = data.rows.filter((o) => o.state === 1 && !have.has(o.id));
      dayMore = { day, rows: dayMore.rows.concat(fresh), offset: dayMore.offset + data.rows.length, total: data.total, loading: false };
    } catch (err) {
      dayMore = { ...dayMore, loading: false };
      showFeedMore();
      return;
    }
    renderFeed(S.live.feed, true);
    showFeedMore();
    // Лента короткая и её конец всё ещё рядом — подгружаем дальше.
    if (nearFeedEnd()) loadMoreToday();
  }

  // Конец ленты близко: в столбик — по окну, на компьютере — по прокрутке самой ленты.
  function nearFeedEnd() {
    if (stacked.matches) return $('feedMore').getBoundingClientRect().top < innerHeight + NEAR_END_PX;
    const box = $('feed').parentElement;
    return box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_END_PX;
  }

  // ---------- оплаты GPT и VPN в той же ленте ----------
  // Лента — оплаты бота звёзд; к ним по времени подмешиваются оплаты проектов (их кометы и столбики — отдельно).
  // Сумма — в рублях (звёзды проектов по закупочной цене звезды), сколько было звёзд — во второй строке.
  const PROJECT_TAG = { ai: 'GPT', vpn: 'VPN', pro: 'Pro' };   // pro — Buddy Pay: PRO в музыкальных ботах за звёзды
  const PROJECT_STARS = ['XTR', 'VPN_UNITS'];
  function projectFeed() {
    const rows = S.live && S.live.projects && Array.isArray(S.live.projects.rows) ? S.live.projects.rows : [];
    return rows.filter((r) => PROJECT_TAG[r.product] && r.ts).map((r) => ({
      id: 'p-' + r.product + '-' + r.id, project: r.product, ts: r.ts, title: r.title, rub: r.rub, amount: r.amount,
      currency: r.currency, first: r.purchase_no === 1, user_id: r.telegram_id,
      who: r.first_name || r.username ? { name: r.first_name || '', username: r.username || '' } : null,
    }));
  }

  /** Оплаты бота звёзд и проектов вместе, новые сверху; оплаты проектов — не раньше самой ранней показанной оплаты бота. */
  function withProjects(rows) {
    const extra = projectFeed();
    if (!extra.length) return rows;
    const at = (o) => o.seen || o.ts;
    const oldest = rows.reduce((min, o) => (at(o) < min ? at(o) : min), rows.length ? at(rows[0]) : '');
    const merged = rows.concat(extra.filter((o) => at(o) >= oldest)).sort((a, b) => (at(a) < at(b) ? 1 : at(a) > at(b) ? -1 : 0));
    return merged;
  }

  // Строка проекта — как строка бота звёзд: значок проекта, что купили и сумма, ниже — кто, «новый» и когда.
  // Нажатие открывает карточку покупателя (все его оплаты у нас), имя — чат в Telegram.
  function projectRow(o, nowMs, fresh) {
    const tag = PROJECT_TAG[o.project], stars = PROJECT_STARS.includes(o.currency);
    const who = People.whoLink(o.who, o.user_id, false);
    const badge = o.who ? People.avatar(o.who, o.user_id, 'badge') : null;
    const open = h('button', {
      class: 'feed-open', type: 'button', onclick: () => (o.user_id ? openUser(o.user_id, o.who) : goProject(o.project)),
      'aria-label': tag + ': ' + (o.title || 'покупка') + ', ' + (o.rub == null ? '' : rub(o.rub))
        + (o.who ? ', ' + People.displayName(o.who, o.user_id) : '') + '. Открыть покупателя',
    });
    open.dataset.order = o.id;
    const ico = h('span', { class: 'feed-ico proj-ico', 'aria-hidden': 'true', text: tag });
    ico.dataset.logo = o.project;
    const item = h('div', { class: 'feed-item' },
      open, ico, badge,
      h('span', { class: 'feed-title', text: tag + ' · ' + (o.title || 'покупка') }),
      h('span', { class: 'feed-sum', text: o.rub == null ? '—' : rub(o.rub) }),
      h('span', { class: 'feed-sub' }, who, who ? h('span', { class: 'sep', text: '·' }) : null,
        stars ? [h('span', { class: 'feed-stars', text: int(o.amount) + ' ⭐' }), h('span', { class: 'sep', text: '·' })] : null,
        newBadge(o), h('span', { class: 'ago' })));
    const li = h('li', { class: fresh ? 'fresh' : null }, item);
    li.dataset.order = o.id;
    setRowTime(li, o, nowMs);
    return li;
  }

  function renderFeed(feed, quiet) {
    const list = $('feed'), seen = S.feedIds, nowMs = ts(S.now).getTime();
    const rows = withProjects(feedRowsToShow(feed));
    const live = new Set(feed.map((o) => o.id));
    if (!rows.length) { feedNodes.clear(); list.replaceChildren(h('li', { class: 'empty', text: 'Оплат пока нет' })); return; }
    const focused = list.contains(document.activeElement) ? document.activeElement.dataset.order : null;
    // Где стояли строки до обновления — чтобы сдвинуть их на новое место плавно, а не скачком.
    // Ленту сейчас не видно (смотрят на глобус) — не меряем: замер пересчитывает всю длинную страницу ровно в момент кометы.
    const before = new Map();
    if (!reduceMotion.matches && feedInView) {
      for (const li of [...list.children].slice(0, FEED_SLIDE_ROWS)) {
        if (li.dataset.order) before.set(li.dataset.order, li.getBoundingClientRect().top);
      }
    }
    const keep = new Set();
    const items = rows.map((o) => {
      const id = String(o.id), sig = rowSig(o), old = feedNodes.get(id);
      keep.add(id);
      if (old && old.sig === sig) {
        old.li.classList.remove('fresh', 'swap');
        setRowTime(old.li, o, nowMs);
        return old.li;
      }
      const fresh = !old && (o.project ? !!S.projRows && !S.projRows.has(o.id) : live.has(o.id) && !!seen && !seen.has(o.id));
      const li = o.project ? projectRow(o, nowMs, fresh) : feedRow(o, nowMs, fresh);
      if (old) li.classList.add('swap');                     // строка обновилась (пришло имя) — мягко проявляем
      else if (!fresh && !live.has(o.id)) li.classList.add('paged');   // подгружена при прокрутке — просто проявляется
      feedNodes.set(id, { li, sig });
      return li;
    });
    for (const id of [...feedNodes.keys()]) if (!keep.has(id)) feedNodes.delete(id);
    // Ставим строки по порядку, трогая только то, что не на месте: остальные остаются в документе как были.
    items.forEach((li, i) => { if (list.children[i] !== li) list.insertBefore(li, list.children[i] || null); });
    while (list.children.length > items.length) list.lastElementChild.remove();
    // Сдвинувшиеся строки (новая оплата сверху толкнула их вниз) доезжают до нового места плавно.
    for (const li of items.slice(0, FEED_SLIDE_ROWS)) {
      const top = before.get(li.dataset.order);
      if (top == null) continue;
      const dy = top - li.getBoundingClientRect().top;
      if (Math.abs(dy) > 0.5 && li.animate) {
        li.animate([{ transform: 'translateY(' + dy.toFixed(1) + 'px)' }, { transform: 'translateY(0)' }],
          { duration: FEED_SLIDE_MS, easing: 'cubic-bezier(.2, .8, .2, 1)' });
      }
    }
    // Если строку с фокусом всё же пришлось переставить — возвращаем фокус на ту же оплату.
    const again = focused && [...list.querySelectorAll('.feed-open')].find((item) => item.dataset.order === focused);
    if (again && document.activeElement !== again) again.focus({ preventScroll: true });
    // Каждая новая оплата — комета к глобусу (сначала ранние, чтобы порядок совпал с лентой).
    // После открытия страницы новые оплаты показывает catchUp — все разом, а не только те, что уместились в ленту.
    if (seen && !document.hidden && !quiet) {
      feed.filter((o) => !seen.has(o.id) && !S.caught.has(o.id)).reverse().forEach((o) => Wall.hit('+' + rub(o.rub)));
    }
    S.feedIds = new Set(feed.map((o) => o.id));
    S.projRows = new Set(projectFeed().map((o) => o.id));   // какие оплаты проектов уже были в ленте (новые — подсвечиваем)
  }

  // Оплаты smartAIbot и VPN — на тот же глобус, своим цветом; под глобусом — суммы за сегодня в рублях
  // (звёзды проектов — по закупочной цене звезды). Большой счётчик и праздник круглых сумм — только магазин.
  function projectComets(pulse, shopRub) {
    Projects.showLegend(pulse, shopRub);
    if (!pulse) return;
    const got = Projects.arrivals(S.projSeen, pulse);
    S.projSeen = got.seen;
    if (!document.hidden) got.fresh.forEach((a) => Wall.hit(a.text, a.kind));
  }

  // ---------- оплаты, пришедшие, пока страницу не открывали ----------
  // На устройстве помним, до какой оплаты дошли (правила отметки — в replay.js).
  const SEEN_KEY = 'buddySeen';
  const MISSED_WAIT_MS = 8000;                                  // дольше ответа о пропущенных оплатах не ждём
  function saveMark(feed) {
    const mark = Replay.markOf(feed);
    if (!mark) return;
    S.mark = mark;                                              // если память устройства недоступна, отметка живёт, пока открыта страница
    try { localStorage.setItem(SEEN_KEY, JSON.stringify(mark)); } catch (err) { /* при следующем открытии покажем оплаты с начала дня */ }
  }
  const loadMark = (now) => S.mark || Replay.readMark(remembered(SEEN_KEY), now);
  const expire = (ms) => new Promise((unused, fail) => { setTimeout(() => fail(new Error('timeout')), ms); });

  /** Страницу открыли или к ней вернулись: все оплаты, пришедшие за это время, прилетают кометами,
   *  а счётчик дня (его придержал applyLive) дорастает до нынешней выручки.
   *  Отметку «досмотрели до сюда» двигает endCatchUp — только когда показ закончился при открытой странице. */
  async function catchUp(live, mark) {
    S.catching = true;
    let shown = false;
    try {
      const data = await Promise.race([get('missed', { since: mark.at }), expire(MISSED_WAIT_MS)]);
      if (document.hidden) return;                              // ушли, не дождавшись, — покажем при возвращении
      const orders = (data.orders || []).filter((order) => !mark.ids.includes(String(order[0])));
      S.caught = new Set(orders.map((order) => order[0]));
      shown = Replay.missed({ orders: orders.map((order) => [order[1], order[2]]), today: sums(live).today }, endCatchUp);
      if (shown) S.away = false;
      else if (Replay.running) S.away = true;                   // идёт звездопад за день — пропущенное покажем после него
    } catch (err) {
      // Сервер не ответил: показываем хотя бы то, что попало в ленту, обычными кометами — и дальше работаем как всегда.
      live.feed.filter((o) => Replay.isUnseen(mark, o)).reverse().forEach((o) => Wall.hit('+' + rub(o.rub)));
    } finally {
      S.hold = false;
      if (!shown) {
        endCatchUp();
        if (!Replay.running && !document.hidden && S.live) renderHero(S.live);
      }
    }
  }
  function endCatchUp() {
    S.catching = false;
    if (document.hidden || S.away || !S.live) return;           // показ прервали — отметка остаётся, покажем заново
    saveMark(S.live.feed);
  }

  // ---------- период, крошки, фильтр ----------
  function seg(host, options, current, onPick, disabled) {
    host.replaceChildren(...options.map(([key, label]) => h('button', {
      type: 'button', text: label, 'aria-pressed': String(key === current),
      disabled: disabled && disabled(key), onclick: () => onPick(key),
    })));
  }

  function renderFilters() {
    const cur = S.trail[S.trail.length - 1];
    seg($('presets'), PRESETS, S.trail.length === 1 ? cur.preset : null,
      (key) => goUp(S.trail.length - 1, [{ preset: key }]));
    const crumbs = $('crumbs');
    const p = period();
    if (S.trail.length === 1) {
      crumbs.replaceChildren(h('span', { class: 'muted', text: rangeText(p.from, p.to) }));
    } else {
      const parts = [];
      S.trail.forEach((item, i) => {
        const r = resolve(item);
        if (i) parts.push(h('span', { class: 'sep', text: '›' }));
        if (i === S.trail.length - 1) parts.push(h('span', { class: 'here', text: r.title }));
        else parts.push(h('button', { type: 'button', text: r.title, onclick: () => goUp(S.trail.length - 1 - i, S.trail.slice(0, i + 1)) }));
      });
      crumbs.replaceChildren(...parts);
    }
    $('filterChip').replaceChildren(S.filter ? h('button', {
      class: 'chip', type: 'button', 'aria-label': 'Убрать фильтр ' + S.filter.label,
      onclick: () => { S.filter = null; reload(); },
    }, 'Только: ' + S.filter.label, h('i', { text: '✕' })) : '');
  }

  // ---------- плитки ----------
  // Мини-график хода показателя по завершённым отрезкам периода.
  function sparkline(key) {
    const pts = S.ov.series.filter((b) => !b.partial && b[key] != null).map((b) => b[key]);
    if (pts.length < 3) return null;
    const max = Math.max(...pts), min = Math.min(...pts), span = max - min || 1;
    const line = 'M' + pts.map((v, i) => (i / (pts.length - 1) * 100).toFixed(1) + ',' + (27 - (v - min) / span * 24).toFixed(1)).join('L');
    return s('svg', { class: 'spark', viewBox: '0 0 100 30', preserveAspectRatio: 'none', 'aria-hidden': 'true' },
      s('path', { class: 'spark-area', d: line + 'L100,30L0,30Z' }),
      s('path', { class: 'spark-line', d: line, pathLength: '1', 'vector-effect': 'non-scaling-stroke' }));
  }

  /** Подпись конверсии: сколько человек купили из смотревших и та же цифра по попыткам (экранам оплаты). */
  function convNote(k) {
    if (k.people != null) {
      return int(k.people_paid) + ' из ' + int(k.people) + ' ' + plural(k.people, 'человека', 'человек', 'человек')
        + (k.conv_attempts != null ? ' · по попыткам ' + pct(k.conv_attempts) : '');
    }
    return k.attempts ? int(k.attempts_paid) + ' из ' + int(k.attempts) + ' попыток' : 'нет данных';
  }

  function renderTiles() {
    const k = S.ov.kpi, p = S.ov.prev || {};
    const tiles = [
      ['rub', k.rub, shortRub, delta(k.rub, p.rub), p.rub != null ? 'было ' + shortRub(p.rub) : ''],
      ['profit', k.profit, shortRub, delta(k.profit, p.profit), k.margin != null ? 'маржа ' + pct(k.margin) : ''],
      ['orders', k.orders, int, delta(k.orders, p.orders), 'средний чек ' + rub(k.avg)],
      ['buyers', k.buyers, int, delta(k.buyers, p.buyers), k.new_buyers != null ? 'из них новых ' + int(k.new_buyers) : ''],
      ['new_users', k.new_users, int, delta(k.new_users, p.new_users),
        k.new_users == null ? (S.filter ? 'не зависит от фильтра' : 'нет данных за этот период')
          : (S.filter && S.filter.dim === 'bot' ? 'пришли в этого бота' : 'сумма по всем ботам')],
      ['conv', k.conv, pct, delta(k.conv, p.conv, 'pp'), convNote(k)],
      ['left', k.left, int, worseUp(delta(k.left, p.left)),
        k.left == null ? 'нет данных' : 'одну цену — ' + int(k.left_one) + ' · несколько — ' + int(k.left - k.left_one)],
    ];
    const pd = period();
    const tilesKey = [pd.from, pd.to, S.filter && S.filter.dim + S.filter.val].join('|');
    $('tiles').classList.toggle('anim', tilesKey !== S.tilesKey);
    S.tilesKey = tilesKey;
    $('tiles').replaceChildren(...tiles.map(([key, raw, fmt, d, sub]) => {
      const value = h('span', { class: 'tile-value', text: raw == null ? '—' : fmt(raw) });
      if (raw != null) countUp(value, S.tilePrev[key] || 0, raw, fmt);
      S.tilePrev[key] = raw;
      return h('button', {
        class: 'tile', type: 'button', 'aria-pressed': String(S.metric === key),
        title: 'Показать на графике: ' + METRICS[key].label,
        onclick: () => { S.metric = key; renderTiles(); renderChart(); },
      },
      h('span', { class: 'tile-label', text: METRICS[key].label }),
      value,
      deltaNode(d) || h('span', { class: 'delta flat', text: ' ' }),
      h('span', { class: 'tile-sub', text: sub }),
      sparkline(key));
    }));

    const notes = [];
    if (S.ov.prev) notes.push('Стрелки — изменение к предыдущему такому же периоду (' + rangeText(S.ov.prev.from, S.ov.prev.to) + ').');
    else notes.push('Сравнивать не с чем: раньше этого периода оплат нет.');
    if (k.bad_orders) notes.push('Возвраты и невыданные заказы: ' + int(k.bad_orders) + ' на ' + rub(k.bad_rub) + ' — в выручку не входят.');
    if (k.noprofit_orders) notes.push('У ' + int(k.noprofit_orders) + ' ' + plural(k.noprofit_orders, 'оплаты', 'оплат', 'оплат') + ' на ' + shortRub(k.noprofit_rub) + ' прибыль в базе не записана — в прибыль они не входят.');
    if (k.users_from) notes.push('Новые пользователи известны с ' + dateText(k.users_from) + '.');
    $('compareNote').textContent = notes.join(' ');
  }

  // ---------- главный график ----------
  function bucketTitle(b, grain) {
    const a = ts(b.from);
    if (grain === 'hour') return dm(a) + ', ' + hm(a) + '–' + hm(ts(b.to));
    if (grain === 'day') return dmy(a) + ', ' + WD[a.getUTCDay()];
    if (grain === 'month') return MONTHS[a.getUTCMonth()] + ' ' + a.getUTCFullYear();
    return rangeText(b.from, b.to);
  }
  function bucketAxis(b, grain, i) {
    const a = ts(b.from);
    if (grain === 'hour') return hm(a);
    if (grain === 'month') return MON_NOM[a.getUTCMonth()] + (a.getUTCMonth() === 0 || i === 0 ? ' ' + String(a.getUTCFullYear()).slice(2) : '');
    return dm(a);
  }
  const MON_NOM = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];

  function metricValue(b, key) {
    const v = b[key];
    if (v == null) return null;
    return key === 'conv' ? v * 100 : v;
  }

  function drill(b, grain) {
    S.trail = S.trail.concat([{ from: b.from, to: b.to, title: bucketTitle(b, grain) }]);
    S.grain = 'auto';
    pushNav(false);
    reload();
    document.querySelector('.filters').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  const weekKit = {
    h, seg, drawBars, delta, deltaNode, ttRow, metrics: METRICS,
    brief: (v, metric) => short(v) + (metric === 'rub' || metric === 'profit' ? ' ₽' : ''),
    dayMonth: (day) => dm(ts(day + ' 00:00:00')),
    dayFull: (day) => bucketTitle({ from: day + ' 00:00:00' }, 'day'),
    open: (day) => drill({ from: day + ' 00:00:00', to: iso(plusDays(ts(day + ' 00:00:00'), 1)) }, 'day'),
  };
  const renderWeek = () => WeekCard.render(S.week, S.metric, S.filter ? ' · ' + S.filter.label : '', weekKit);

  function renderChart() {
    renderWeek();
    const ov = S.ov, grain = ov.grain, meta = METRICS[S.metric];
    const g = GRAINS.find((x) => x[0] === grain);
    const p = period();
    $('chartTitle').textContent = meta.label + ' по ' + g[2] + (S.filter ? ' · ' + S.filter.label : '');
    const canPick = grain !== 'hour';
    $('chartHint').textContent = canPick
      ? 'Нажмите на столбик, чтобы открыть этот период. Бледный столбик — период ещё идёт.'
      : 'Бледный столбик — час ещё идёт.';

    const hours = (ts(p.to) - ts(p.from)) / 36e5;
    seg($('grains'), GRAINS, grain, (key) => { S.grain = key; reload(); }, (key) => (
      (key === 'hour' && hours > 15 * 24) || (key === 'day' && hours > 430 * 24)
      || (key === 'week' && hours < 14 * 24) || (key === 'month' && hours < 60 * 24)));
    // По дням можно сравнить и с тем же днём прошлой недели: в выходные обычно покупают больше.
    const byWeek = grain === 'day' && Array.isArray(ov.week);
    $('against').hidden = !byWeek || S.view !== 'chart';
    seg($('against'), AGAINST, S.against, (key) => {
      S.against = key;
      S.chartKey = null;                                      // полоска изменений — заново, с анимацией
      try { localStorage.setItem(AGAINST_KEY, key); } catch (err) { /* без памяти — выбор до закрытия страницы */ }
      renderChart();
    });
    seg($('views'), [['chart', 'График'], ['table', 'Таблица']], S.view, (key) => { S.view = key; renderChart(); });

    const rows = ov.series;
    const chart = $('chart'), table = $('chartTable');
    chart.hidden = S.view !== 'chart';
    table.hidden = S.view !== 'table';

    if (S.view === 'table') {
      const cols = [['rub', 'Выручка', rub], ['profit', 'Прибыль', rub], ['orders', 'Оплаты', int], ['buyers', 'Покупатели', int],
        ['new_users', 'Новые пользователи', int], ['conv', 'Купили из смотревших', (v) => pct(v)], ['left', 'Смотрели и ушли', int]];
      table.replaceChildren(h('table', {},
        h('thead', {}, h('tr', {}, h('th', { text: 'Период' }), cols.map((c) => h('th', { text: c[1] })))),
        h('tbody', {}, rows.slice().reverse().map((b) => h('tr', {
          class: canPick ? 'click' : null, tabindex: canPick ? '0' : null,
          onclick: canPick ? () => drill(b, grain) : null,
          onkeydown: canPick ? (ev) => { if (ev.key === 'Enter') drill(b, grain); } : null,
        }, h('td', { text: bucketTitle(b, grain) + (b.partial ? ' · ещё идёт' : '') }),
        cols.map((c) => h('td', { text: b[c[0]] == null ? '—' : c[2](b[c[0]]) })))))));
      return;
    }

    const items = rows.map((b, i) => ({ value: metricValue(b, S.metric), partial: b.partial, axis: bucketAxis(b, grain, i) }));
    if (!items.some((it) => it.value)) {
      chart.replaceChildren(h('p', { class: 'empty', text: 'За этот период данных нет.' }));
      return;
    }
    const weekVals = byWeek ? rows.map((b, i) => (ov.week[i] ? metricValue(ov.week[i], S.metric) : null)) : null;
    const toWeek = !!weekVals && S.against === 'week';
    const chartKey = [p.from, p.to, grain, S.metric, S.filter && S.filter.dim + S.filter.val].join('|');
    const animate = chartKey !== S.chartKey;
    S.chartKey = chartKey;
    drawBars(chart, items, {
      animate,
      label: $('chartTitle').textContent,
      axis: meta.axis, whole: meta.whole || meta.percent,
      cap: (v) => (meta.percent ? meta.full(v) : short(v) + (S.metric === 'rub' || S.metric === 'profit' ? ' ₽' : '')),
      strip: rows.length > 1 || toWeek,
      against: toWeek ? weekVals : null,
      stripTitle: 'Изменение к ' + (toWeek ? 'тому же дню прошлой недели' : g[3]) + (chart.clientWidth > 560 ? ': зелёное — рост, красное — падение' : ''),
      stripFmt: (v) => (meta.percent ? NF1.format(v) + ' п. п.' : short(v)),
      minLabel: grain === 'hour' ? 46 : 56,
      pick: canPick ? (i) => drill(rows[i], grain) : null,
      aria: (i) => bucketTitle(rows[i], grain) + ': ' + (items[i].value == null ? 'нет данных' : meta.full(items[i].value)),
      tip: (i) => {
        const b = rows[i], v = items[i].value;
        const versus = (base, to) => h('div', {}, deltaNode(meta.percent ? delta(v / 100, base / 100, 'pp') : delta(v, base)),
          h('span', { class: 'muted', text: ' ' + to
            + (meta.percent ? '' : ' (' + (v >= base ? '+' : '−') + meta.full(Math.abs(v - base)) + ')') }));
        const out = [
          h('div', { class: 'tt-title', text: bucketTitle(b, grain) + (b.partial ? ' · ещё идёт' : '') }),
          h('div', { class: 'tt-value', text: v == null ? 'нет данных' : meta.full(v) }),
        ];
        const prev = i > 0 && !b.partial && !items[i - 1].partial ? items[i - 1].value : null;
        if (v != null && prev != null && v !== prev) out.push(versus(prev, 'к ' + g[3]));
        if (v != null && weekVals && weekVals[i] != null && (v || weekVals[i])) {
          out.push(versus(weekVals[i], Weekday.toDate(ov.week[i].day) + (b.partial ? ' в это время' : '')));
        }
        out.push(h('hr'));
        if (S.metric !== 'rub') out.push(ttRow('Выручка', rub(b.rub)));
        if (S.metric !== 'profit') out.push(ttRow('Прибыль', rub(b.profit)));
        if (S.metric !== 'orders') out.push(ttRow('Оплат', int(b.orders)));
        if (S.metric !== 'buyers') out.push(ttRow('Покупателей', int(b.buyers)));
        if (canPick) out.push(h('div', { class: 'tt-hint', text: 'Нажмите, чтобы открыть этот период' }));
        return out;
      },
    });
  }

  // ---------- где рост, где потери ----------
  function renderBreakdown() {
    const bd = S.bd;
    seg($('bys'), BYS, S.by, (key) => { S.by = key; reload(); });
    seg($('bsorts'), [['rub', 'По выручке'], ['change', 'По росту и падению']], S.bsort,
      (key) => { S.bsort = key; renderBreakdown(); }, (key) => key === 'change' && !bd.has_prev);
    const rows = bd.rows.slice();
    if (S.bsort === 'change' && bd.has_prev) rows.sort((a, b) => (b.rub - b.prev_rub) - (a.rub - a.prev_rub));
    const total = rows.reduce((acc, r) => acc + r.rub, 0);
    const max = Math.max(1, ...rows.map((r) => r.rub));
    const showConv = CONV_BYS.includes(S.by);
    const host = $('breakdown');
    if (!rows.length) { host.replaceChildren(h('p', { class: 'empty', text: 'За этот период оплат нет.' })); return; }

    const head = h('div', { class: 'brow head' },
      h('span', { text: BYS.find((x) => x[0] === S.by)[1] }), h('span', { text: '' }), h('span', { text: 'Выручка' }),
      h('span', { class: 'opt2', text: 'Доля' }), h('span', { class: 'opt', text: 'Оплат' }), h('span', { class: 'opt2', text: 'Прибыль' }),
      h('span', { class: 'opt', text: 'Конверсия' }), h('span', { class: 'd', text: bd.has_prev ? 'Изменение выручки' : '' }));

    const pd = period();
    const breakKey = [S.by, S.bsort, pd.from, pd.to, S.filter && S.filter.dim + S.filter.val].join('|');
    const animate = breakKey !== S.breakKey;
    S.breakKey = breakKey;
    const fills = [];
    const body = rows.map((r) => {
      const name = r.key == null ? 'Остальные (' + r.others + ')' : dimLabel(S.by, r.key);
      const d = bd.has_prev ? delta(r.rub, r.prev_rub) : null;
      const diff = bd.has_prev ? r.rub - r.prev_rub : 0;
      const fill = h('i');
      const width = Math.max(0, r.rub / max * 100) + '%';
      fill.style.width = animate ? '0%' : width;
      fills.push([fill, width]);
      const cells = [
        h('span', { text: name, title: name }),
        h('span', { class: 'track' }, fill),
        h('span', { class: 'strong', text: rub(r.rub) }),
        h('span', { class: 'opt2', text: total ? pct(r.rub / total) : '—' }),
        h('span', { class: 'opt', text: int(r.orders) }),
        h('span', { class: 'opt2', text: rub(r.profit) }),
        h('span', { class: 'opt', text: showConv && r.conv != null ? pct(r.conv) : '—' }),
        h('span', { class: 'd' }, d ? [deltaNode(d), h('small', { text: (diff >= 0 ? '+' : '−') + shortRub(Math.abs(diff)) })]
          : (bd.has_prev ? h('span', { class: 'delta flat', text: '—' }) : '')),
      ];
      if (r.key == null) return h('div', { class: 'brow' }, cells);
      const active = S.filter && S.filter.dim === S.by && S.filter.val === r.key;
      return h('button', {
        class: 'brow', type: 'button', 'aria-pressed': String(!!active),
        title: active ? 'Убрать фильтр' : 'Показать всё только по: ' + name,
        onclick: () => { S.filter = active ? null : { dim: S.by, val: r.key, label: name }; reload(); },
      }, cells);
    });
    host.replaceChildren(head, ...body);
    if (animate) requestAnimationFrame(() => requestAnimationFrame(() => { for (const [el, width] of fills) el.style.width = width; }));
  }

  // ---------- покупатели и оплаты ----------
  function sortHead(label, key) {
    const th = h('th', {}, h('button', {
      type: 'button', text: label + (S.sort === key ? (S.dir === 'desc' ? ' ↓' : ' ↑') : ''),
      onclick: () => { S.dir = S.sort === key && S.dir === 'desc' ? 'asc' : 'desc'; S.sort = key; loadList(false); },
    }));
    if (S.sort === key) th.setAttribute('aria-sort', S.dir === 'desc' ? 'descending' : 'ascending');
    return th;
  }
  const clickRow = (row, cells) => h('tr', {
    class: 'click', tabindex: '0', onclick: () => openUser(row.user_id, row.who),
    onkeydown: (ev) => { if (ev.key === 'Enter') openUser(row.user_id, row.who); },
  }, cells);
  // Покупатель в таблице и списке: аватарка и имя (ID — в подсказке), а пока имени не знаем — ID.
  const buyerName = (row) => h('span', { class: 'buyer', title: 'ID ' + row.user_id },
    People.avatar(row.who, row.user_id), h('span', { class: 'buyer-name', text: People.displayName(row.who, row.user_id) }));

  function orderCells(o, withUser) {
    return [
      h('td', { text: whenText(o.ts, true) }),
      withUser ? h('td', { class: 'l' }, buyerName(o), newBadge(o)) : null,
      h('td', { class: 'l' }, orderTitle(o), withUser ? null : newBadge(o),
        o.state === 2 ? h('span', { class: 'badge bad', text: 'возврат или не выдан' }) : null),
      h('td', { text: rub(o.rub) }),
      h('td', { text: o.state === 2 ? '—' : rub(o.profit) }),
      h('td', { class: 'l', text: whereText(o) }),
      h('td', { class: 'l', text: dimLabel('method', o.method) }),
    ];
  }

  // На телефоне вместо широкой таблицы — строки, как в ленте.
  function payRow(o, withUser) {
    const bad = o.state === 2;
    const sub = [whenText(o.ts), withUser ? People.displayName(o.who, o.user_id) : null, whereText(o), dimLabel('method', o.method)];
    return h('li', {}, h(withUser ? 'button' : 'div', {
      class: 'row-item iconed', type: withUser ? 'button' : null, onclick: withUser ? () => openUser(o.user_id, o.who) : null,
    },
    productIcon(o),
    h('span', { class: 'feed-main' },
      h('span', { class: 'feed-title' }, orderTitle(o, true), newBadge(o), bad ? h('span', { class: 'badge bad', text: 'возврат или не выдан' }) : null),
      h('span', { class: 'feed-sub', text: sub.filter(Boolean).join(' · ') })),
    h('span', { class: 'feed-sum' }, rub(o.rub), h('small', { class: bad ? 'none' : null, text: bad ? '—' : profitText(o.profit) }))));
  }
  function buyerRow(r, i, whole) {
    return h('li', {}, h('button', { class: 'row-item ranked', type: 'button', onclick: () => openUser(r.user_id, r.who) },
      h('span', { class: 'row-rank', text: String(i + 1) }),
      h('span', { class: 'feed-main' },
        h('span', { class: 'feed-title' }, buyerName(r), r.is_new && !whole ? h('span', { class: 'badge new', text: 'новый' }) : null),
        h('span', { class: 'feed-sub', text: int(r.orders) + ' ' + plural(r.orders, 'оплата', 'оплаты', 'оплат') + ' · последняя ' + whenText(r.last) })),
      h('span', { class: 'feed-sum' }, rub(r.rub), h('small', { text: profitText(r.profit) }))));
  }

  function renderList() {
    seg($('tabs'), [['buyers', 'Покупатели'], ['payments', 'Оплаты']], S.tab, (key) => { S.tab = key; loadList(false); });
    $('searchBox').hidden = S.tab !== 'buyers';
    $('sortBox').hidden = S.tab !== 'buyers';
    $('sortSel').value = S.sort;
    const host = $('list');
    const p = period();
    const whole = p.preset === 'all';
    if (isPhone()) {
      $('listNote').textContent = S.tab === 'buyers'
        ? 'Покупателей за период: ' + int(S.total) + '. Нажмите на строку — откроется всё по покупателю.'
        : 'Оплат за период: ' + int(S.total) + '. Сверху — самые свежие.';
      host.replaceChildren(h('ol', { class: 'rows' }, S.tab === 'buyers'
        ? S.rows.map((r, i) => buyerRow(r, i, whole)) : S.rows.map((o) => payRow(o, true))));
    } else if (S.tab === 'buyers') {
      $('listNote').textContent = 'Покупателей за период: ' + int(S.total) + '. Нажмите на строку — откроется всё по этому покупателю.';
      host.replaceChildren(h('table', {},
        h('thead', {}, h('tr', {}, h('th', { text: '№' }), h('th', { class: 'l', text: 'Покупатель' }),
          sortHead('Выручка', 'rub'), sortHead('Прибыль', 'profit'), sortHead('Оплат', 'orders'), sortHead('Средний чек', 'avg'),
          sortHead('Последняя оплата', 'last'), whole ? null : h('th', { text: 'За всё время' }), h('th', { class: 'l', text: 'Откуда пришёл' }))),
        h('tbody', {}, S.rows.map((r, i) => clickRow(r, [
          h('td', { text: String(i + 1) }),
          h('td', { class: 'l' }, buyerName(r), r.is_new && !whole ? h('span', { class: 'badge new', text: 'новый' }) : null),
          h('td', { text: rub(r.rub) }), h('td', { text: rub(r.profit) }), h('td', { text: int(r.orders) }),
          h('td', { text: rub(r.avg) }), h('td', { text: whenText(r.last) }),
          whole ? null : h('td', { text: rub(r.life_rub) }),
          h('td', { class: 'l', text: dimLabel('label', r.label) }),
        ])))));
    } else {
      $('listNote').textContent = 'Оплат за период: ' + int(S.total) + '. Сверху — самые свежие.';
      host.replaceChildren(h('table', {},
        h('thead', {}, h('tr', {}, h('th', { text: 'Когда' }), h('th', { class: 'l', text: 'Покупатель' }), h('th', { class: 'l', text: 'Что купил' }),
          h('th', { text: 'Сумма' }), h('th', { text: 'Прибыль' }), h('th', { class: 'l', text: 'Где' }), h('th', { class: 'l', text: 'Чем платил' }))),
        h('tbody', {}, S.rows.map((o) => clickRow(o, orderCells(o, true))))));
    }
    if (!S.rows.length) host.replaceChildren(h('p', { class: 'empty', text: S.q ? 'Никого не нашлось.' : 'За этот период оплат нет.' }));
    $('more').hidden = S.rows.length >= S.total;
  }

  async function loadList(append) {
    const seq = S.seq;
    const params = Object.assign(scope(), { offset: append ? S.rows.length : 0, limit: 50 });
    let data;
    if (S.tab === 'buyers') data = await get('buyers', Object.assign(params, { sort: S.sort, dir: S.dir, q: S.q }));
    else data = await get('payments', params);
    if (seq !== S.seq) return;
    S.rows = append ? S.rows.concat(data.rows) : data.rows;
    S.total = data.total;
    renderList();
  }

  // ---------- карточка покупателя ----------
  let lastFocus = null;
  // Вверху карточки — кто это: аватарка, имя, ник и ID, кнопка чата в Telegram (если есть ник).
  function whoCard(who, id) {
    const url = People.chatUrl(who);
    const nick = who && who.username ? '@' + who.username + ' · ' : '';
    return h('div', { class: 'who-card' },
      People.avatar(who, id, 'lg'),
      h('div', { class: 'who-card-text' },
        h('strong', { text: People.displayName(who, id) }),
        h('span', { class: 'muted', text: nick + 'ID ' + id })),
      url ? h('a', { class: 'btn primary', href: url, text: 'Написать в Telegram' }) : null);   // tg:// — сразу в приложение
  }

  // ---------- карточка покупателя: он же в GPT и VPN (тот же Telegram ID) ----------
  /** «Всего у нас»: сумма во всех проектах и строка на каждый, где платил; строка проекта открывает его страницу. */
  function personPlaces(u, pr) {
    const places = [['stars', 'Звёзды', u.orders, u.rub, u.last]]
      .concat(Object.entries(pr).map(([key, t]) => [key, PROJECT_TAG[key] || t.name, t.payments, t.rub, t.last]))
      .filter(([, , n]) => n > 0);
    const total = places.reduce((sum, place) => sum + place[3], 0);
    return h('div', { class: 'card person-all' },
      h('div', { class: 'eyebrow', text: 'Всего у нас' }),
      h('div', { class: 'person-total', text: rub(total) }),
      h('ul', { class: 'person-places' }, places.map(([kind, name, n, sum, last]) => {
        const row = [h('i'), h('span', { class: 'pp-name', text: name }), h('span', { class: 'pp-sum', text: rub(sum) }),
          h('span', { class: 'pp-sub', text: int(n) + ' ' + plural(n, 'оплата', 'оплаты', 'оплат') + (last ? ' · последняя ' + whenText(last) : '') })];
        const li = h('li', {}, kind === 'stars' ? row : h('button', {
          type: 'button', class: 'pp-open', 'aria-label': name + ': открыть страницу проекта',
          onclick: () => { closeUser(); goProject(kind); },
        }, row));
        li.dataset.kind = kind;
        return li;
      })));
  }

  /** Все оплаты человека в GPT и VPN: сумма в рублях, сколько было звёзд, номер покупки или возврат. */
  function personProjectPays(rows) {
    return h('div', { class: 'card' }, h('h3', { text: 'Оплаты в GPT и VPN' }),
      h('ol', { class: 'proj-last' }, rows.map((r) => {
        const stars = PROJECT_STARS.includes(r.currency);
        const tag = r.refunded ? 'возврат' : r.purchase_no === 1 ? 'первая покупка' : r.purchase_no ? r.purchase_no + '-я покупка' : '';
        return h('li', { class: r.refunded ? 'refunded' : null },
          h('div', { class: 'proj-last-main' },
            h('span', { class: 'proj-last-title', text: (PROJECT_TAG[r.product] || r.product) + ' · ' + (r.title || 'покупка') }),
            h('span', { class: 'proj-last-sum', text: r.rub == null ? '—' : rub(r.rub) })),
          h('div', { class: 'proj-last-sub' }, h('span', { text: whenText(r.ts) }),
            stars ? h('span', { text: int(r.amount) + ' ⭐' }) : null,
            tag ? h('span', { class: r.purchase_no === 1 && !r.refunded ? 'proj-first' : 'proj-nth', text: tag }) : null));
      })));
  }

  /** Сообщения рассылки человеку: какая группа, когда, и купил ли за неделю после (и на сколько).
   *  У писем GPT и VPN (m.project) речь только об оплатах самого проекта. */
  function personMessages(list) {
    const ul = h('ul', { class: 'person-wb' });
    for (const m of list) {
      const result = !m.delivered ? 'не дошло — бот заблокирован'
        : m.bought ? (m.project ? 'оплатил ' + m.project : 'купил') + ' после: ' + int(m.bought) + ' '
          + plural(m.bought, 'оплата', 'оплаты', 'оплат') + ' на ' + rub(m.rub)
          : (m.over ? 'за неделю после ' : 'пока ') + (m.project ? m.project + ' не оплатил' : 'не купил');
      ul.append(h('li', { class: m.bought ? 'won' : null }, h('span', { class: 'person-wb-what', text: m.title + ' · ' + whenText(m.sent) }),
        h('span', { class: 'person-wb-result', text: result })));
    }
    return h('div', { class: 'card' }, h('h3', { text: 'Рассылки' }), ul);
  }

  const PRICE_KIND = { sub: 'цена подписчика', regular: 'обычная цена (без подписки на канал)' };

  /** Что человек делал в ботах: экраны оплаты (что выбирал, по какой цене, оплатил ли) и последние действия
   *  вместе с нашими рассылками и его оплатами. Тем же видом — что делал в VPN (title). */
  function personActivity(a, title = 'Что делал в ботах') {
    const box = h('div', { class: 'card' }, h('h3', { text: title }));
    if (a.screens && a.screens.length) {
      const ul = h('ul', { class: 'person-wb' });
      for (const s of a.screens) {
        const result = s.paid === 1 ? 'оплатил' : s.paid === 0 ? 'не оплатил' : 'ещё решает';
        ul.append(h('li', { class: s.paid === 1 ? 'won' : null },
          h('span', { class: 'person-wb-what', text: 'Экран оплаты · ' + s.what + ' · ' + whenText(s.ts) }),
          h('span', { class: 'person-wb-result', text: result + (PRICE_KIND[s.price] ? ' · ' + PRICE_KIND[s.price] : '') })));
      }
      box.append(ul);
    }
    if (a.actions && a.actions.length) {
      const ul = h('ul', { class: 'person-acts' });
      for (const x of a.actions) {
        // наши рассылки и его оплаты выделены: видно, что он делал между сообщением и покупкой;
        // покупка после отказа «нет username» с гифкой — с пометкой
        ul.append(h('li', { class: x.ours ? 'ours' : x.paid ? 'paid' : null }, h('span', { class: 'person-act-when', text: whenText(x.ts) }),
          h('span', { class: 'person-act-what' }, x.text, x.mark ? h('span', { class: 'person-act-mark', text: x.mark }) : null),
          h('span', { class: 'person-act-bot', text: x.bot })));
      }
      box.append(ul);
    }
    return box;
  }

  const GPT_TASKS = { chat: 'чат', image: 'картинки', video: 'видео', music: 'музыка', voice: 'голос' };
  const GPT_PLANS = { plus: 'Plus', pro: 'Pro' };

  /** Человек в GPT-боте (вход GPT): когда пришёл и заходил, во что упирался, сколько осталось бесплатного и токенов,
   *  тариф и оплаты. Переписки вход не отдаёт. */
  function personGpt(g) {
    const fact = (name, value) => (value ? h('div', {}, h('dt', { text: name }), h('dd', { text: value })) : null);
    const left = (n, out, word) => (n == null ? null : out ? word + ': кончились' : word + ': осталось ' + int(n));
    const tasks = Object.entries(g.tasks || {}).filter(([, n]) => n > 0)
      .map(([t, n]) => (GPT_TASKS[t] || t) + ' ' + int(n)).join(' · ');
    const units = [['картинок', g.photo_units], ['видео', g.video_units], ['музыки', g.music_units]]
      .filter(([, n]) => n > 0).map(([w, n]) => w + ' ' + int(n)).join(' · ');
    const plan = g.plan ? (GPT_PLANS[g.plan] || g.plan) + (g.plan_until ? ' до ' + whenText(g.plan_until) : '')
      + (g.plan_tokens != null ? ' · токенов по тарифу ' + int(g.plan_tokens) : '') : null;
    return h('div', { class: 'card' }, h('h3', { text: 'GPT-бот' }), h('dl', { class: 'facts' },
      fact('Пришёл', g.registered ? whenText(g.registered) : null),
      fact('Последний заход', g.seen ? whenText(g.seen) : null),
      fact('Бесплатное на неделе', [left(g.text_left, g.text_out, 'сообщения'), left(g.photo_left, g.photo_out, 'картинки')]
        .filter(Boolean).join(' · ') || null),
      fact('Бот отказывал', g.hit ? int(g.refusals) + ' ' + plural(g.refusals || 0, 'раз', 'раза', 'раз')
        + (tasks ? ': ' + tasks : '') + (g.last_hit ? ' · последний ' + whenText(g.last_hit) : '') : g.hit === 0 ? 'ни разу' : null),
      fact('Токены', g.balance != null ? int(g.balance) : null),
      fact('Пакеты', units || null),
      fact('Тариф', plan),
      fact('Платил в GPT', g.payments ? int(g.payments) + ' ' + plural(g.payments, 'раз', 'раза', 'раз')
        + (g.last_paid ? ' · последний ' + whenText(g.last_paid) : '') : 'нет'),
      fact('Данные GPT от', g.updated ? whenText(g.updated) : null)), g.journey ? personGptJourney(g.journey) : null);
  }

  // Путь человека в GPT-боте (вход GPT, раздел people), его заказы, последние генерации и письма, которые бот слал сам
  const GPT_LETTERS = { 'd1-all': '1-й день', 'd4-photo': '4-й день, фото', 'd10-alive': '10-й день',
    't-3days': 'за 3 дня до конца тарифа', 't-last': 'последний день тарифа' };
  const GPT_STATUS = { SUCCESS: 'оплачен', PENDING: 'не оплачен', completed: 'удалась', failed: 'сорвалась',
    cancelled: 'отменена', succeeded: 'удалась' };
  const GPT_METHODS = { SBP: 'СБП', crypto: 'крипта', tribute: 'Tribute', stars: 'звёзды', XTR: 'звёзды' };
  function gptProduct(o) {
    if (o.product === 'plus' || o.product === 'pro') return GPT_PLANS[o.product];
    return o.credits ? int(o.credits) + ' ' + plural(o.credits, 'токен', 'токена', 'токенов') : o.product;
  }
  function personGptJourney(j) {
    const fact = (name, value) => (value ? h('div', {}, h('dt', { text: name }), h('dd', { text: value })) : null);
    const when = (label, ts) => (ts ? label + ' ' + dateText(ts) : null);
    const kinds = [['чат', j.chats], ['картинки', j.images], ['видео', j.videos], ['голос', j.voices], ['музыка', j.music]]
      .filter(([, n]) => n > 0).map(([w, n]) => w + ' ' + int(n)).join(' · ');
    const reqs = j.requests ? int(j.requests) + ' · удалось ' + int(j.completed) + (j.failed ? ' · сорвалось ' + int(j.failed) : '')
      + (j.cancelled ? ' · отменено ' + int(j.cancelled) : '') : null;
    const out = [h('dl', { class: 'facts' },
      fact('Откуда пришёл', j.source ? j.source + (j.invited ? ' · по приглашению' : '') : null),
      fact('Заблокировал бота', j.blocked ? whenText(j.blocked) : null),
      fact('Нажимал', [when('меню', j.menu_click), when('подарок', j.gift_click), when('оплату', j.checkout_click)]
        .filter(Boolean).join(' · ') || null),
      fact('Первый раз упёрся в лимит', j.first_wall ? whenText(j.first_wall) : null),
      fact('Запросов', reqs),
      fact('Что делал', kinds || null),
      fact('Списано токенов', j.charged_tokens ? int(j.charged_tokens) : null),
      fact('Заказов', j.orders ? int(j.orders) + (j.pending ? ' · не оплачено ' + int(j.pending) : '') : null),
      fact('Письма бота', (j.letters || []).map((l) => (GPT_LETTERS[l.letter] || l.letter) + ' ' + dateText(l.day)
        + (l.pressed ? ' (нажал)' : '')).join(' · ') || null))];
    const table = (title, head, rows) => h('div', { class: 'table-wrap' }, h('table', {},
      h('caption', { class: 'muted', text: title }),
      h('thead', {}, h('tr', {}, head.map((t, i) => h('th', { class: i ? '' : 'l', text: t })))),
      h('tbody', {}, rows.map((r) => h('tr', {}, r.map((t, i) => h('td', { class: i ? '' : 'l', text: t })))))));
    if ((j.orders_list || []).length) {
      out.push(table('Заказы в GPT', ['Когда', 'Что', 'Чем', 'Сумма', 'Итог'], j.orders_list.map((o) => [
        whenText(o.opened), gptProduct(o), GPT_METHODS[o.method] || o.method,
        o.rub != null ? rub(o.rub) : '—', GPT_STATUS[o.status] || o.status || '—'])));
    }
    if ((j.gens || []).length) {
      out.push(table('Последние генерации', ['Когда', 'Что', 'Модель', 'Итог'], j.gens.map((x) => [
        whenText(x.at), GPT_TASKS[x.task] || x.task, x.model,
        (GPT_STATUS[x.status] || x.status || '—') + (x.failure ? ': ' + x.failure : '')])));
    }
    return h('div', { class: 'gpt-journey' }, ...out);
  }

  async function openUser(id, who) {
    hideTip();
    if ($('drawer').hidden) {
      lastFocus = document.activeElement;
      pushNav(true);
    }
    $('userTitle').textContent = People.displayName(who, id);
    $('userBody').replaceChildren(h('p', { class: 'muted', text: 'Загружаю…' }));
    $('drawer').hidden = false;
    $('scrim').hidden = false;
    $('drawerClose').focus();
    let u;
    try { u = await get('user', { id }); } catch (err) {
      if (locked) return;
      $('userBody').replaceChildren(h('p', { class: 'empty', text: 'Не получилось загрузить покупателя.' }));
      return;
    }
    const tile = (label, value, sub) => h('div', { class: 'tile' }, h('span', { class: 'tile-label', text: label }),
      h('span', { class: 'tile-value', text: value }), sub ? h('span', { class: 'tile-sub', text: sub }) : null);
    const fact = (name, value) => h('div', {}, h('dt', { text: name }), h('dd', { text: value }));
    const known = u.who || who;
    $('userTitle').textContent = People.displayName(known, id);
    const pr = (u.projects && u.projects.totals) || {};
    const inProjects = Object.keys(pr).length > 0;
    const body = [whoCard(known, id)];
    if (u.winback && u.winback.length) body.push(personMessages(u.winback));   // что ему писала рассылка и купил ли после
    const act = u.activity;                                  // что делал в ботах: экраны оплаты и последние действия
    if (act && ((act.actions && act.actions.length) || (act.screens && act.screens.length))) body.push(personActivity(act));
    if (u.gpt) body.push(personGpt(u.gpt));                // заходы, лимиты, токены и тариф в GPT-боте
    const inVpn = Array.isArray(u.vpn) && u.vpn.length > 0;  // что делал в VPN: бот, приложение, сервер
    if (inVpn) body.push(personActivity({ actions: u.vpn }, 'Что делал в VPN'));
    if (inProjects) body.push(personPlaces(u, pr), personProjectPays(u.projects.rows || []));
    if ((inProjects || u.gpt || inVpn) && !u.orders) {                 // в боте звёзд не покупал — его цифр не показываем
      body.push(h('p', { class: 'muted person-none', text: 'В боте звёзд (и в Gram и Steam) не покупал.' }));
      $('userBody').replaceChildren(...body);
      return;
    }
    if (inProjects) body.push(h('h3', { class: 'person-section', text: 'Бот звёзд' }));
    body.push(
      h('div', { class: 'mini-tiles' },
        tile('Принёс выручки', shortRub(u.rub)), tile('Принёс прибыли', shortRub(u.profit)),
        tile('Оплат', int(u.orders)), tile('Средний чек', rub(u.avg))),
      h('div', { class: 'card' }, h('dl', { class: 'facts' },
        fact('Первая оплата', u.first ? whenText(u.first) : 'не покупал'),
        fact('Последняя оплата', u.last ? whenText(u.last) : '—'),
        fact('В боте', u.registered ? 'с ' + dateText(u.registered) : (u.registered_before ? 'раньше ' + dateText(u.registered_before) : '—')),
        fact('Откуда пришёл', dimLabel('label', u.label)),
        fact('Начинал покупку и не оплатил', int(Math.max(0, u.attempts - u.attempts_paid)) + ' ' + plural(Math.max(0, u.attempts - u.attempts_paid), 'раз', 'раза', 'раз')),
        fact('Язык', u.lang || '—'))));
    const chartHost = h('div', { class: 'chart', id: 'userChart' });
    if (u.months.length > 1) body.push(h('div', { class: 'card' }, h('h3', { text: 'Выручка от покупателя по месяцам' }), chartHost));
    if (u.products.length) {
      body.push(h('div', { class: 'card' }, h('h3', { text: 'Что покупает' }), h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', { text: 'Товар' }), h('th', { text: 'Оплат' }), h('th', { text: 'Выручка' }), h('th', { text: 'Прибыль' }))),
        h('tbody', {}, u.products.map((r) => h('tr', {}, h('td', { text: dimLabel('product', r.key) }), h('td', { text: int(r.orders) }),
          h('td', { text: rub(r.rub) }), h('td', { text: rub(r.profit) }))))))));
    }
    body.push(h('div', { class: 'card' }, h('h3', { text: 'Все оплаты' + (u.list.length >= 500 ? ' (последние 500)' : '') }),
      !u.list.length ? h('p', { class: 'empty', text: 'Оплат нет.' })
        : isPhone() ? h('ol', { class: 'rows' }, u.list.map((o) => payRow(o, false)))
        : h('div', { class: 'table-wrap' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', { text: 'Когда' }), h('th', { class: 'l', text: 'Что купил' }), h('th', { text: 'Сумма' }),
          h('th', { text: 'Прибыль' }), h('th', { class: 'l', text: 'Где' }), h('th', { class: 'l', text: 'Чем платил' }))),
        h('tbody', {}, u.list.map((o) => h('tr', {}, orderCells(o, false))))))));
    $('userBody').replaceChildren(...body);
    if (u.months.length > 1) {
      // Месяцы без покупок тоже показываем — видно паузы.
      const filled = [];
      const map = new Map(u.months.map((mth) => [mth.k, mth]));
      let cur = ts(u.months[0].k + '-01');
      const end = ts(u.months[u.months.length - 1].k + '-01');
      while (cur <= end) {
        const key = cur.toISOString().slice(0, 7);
        filled.push(map.get(key) || { k: key, rub: 0, orders: 0, profit: 0 });
        cur = new Date(Date.UTC(cur.getUTCFullYear(), cur.getUTCMonth() + 1, 1));
      }
      drawBars(chartHost, filled.map((mth, i) => {
        const d = ts(mth.k + '-01');
        return { value: mth.rub, axis: MON_NOM[d.getUTCMonth()] + (d.getUTCMonth() === 0 || i === 0 ? ' ' + String(d.getUTCFullYear()).slice(2) : '') };
      }), {
        animate: true, height: 150, axis: axisText, cap: (v) => short(v) + ' ₽', minLabel: 48, label: 'Выручка от покупателя по месяцам',
        tip: (i) => {
          const mth = filled[i], d = ts(mth.k + '-01');
          return [h('div', { class: 'tt-title', text: MONTHS[d.getUTCMonth()] + ' ' + d.getUTCFullYear() }),
            h('div', { class: 'tt-value', text: rub(mth.rub) }), ttRow('Оплат', int(mth.orders)), ttRow('Прибыль', rub(mth.profit))];
        },
      });
    }
  }
  function hideUser() {
    $('drawer').hidden = true;
    $('scrim').hidden = true;
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }
  function closeUser() {
    if (history.state && history.state.drawer) history.back();   // дальше — в обработчике popstate
    else hideUser();
  }

  // ---------- загрузка и обновление ----------
  async function reload() {
    const seq = ++S.seq;
    renderFilters();
    for (const id of ['tiles', 'chartCard', 'weekCard', 'breakCard', 'listCard']) $(id).classList.add('loadingfade');
    try {
      const sc = scope();
      const [ov, bd, week] = await Promise.all([
        get('overview', Object.assign({ g: S.grain }, sc)),
        get('breakdown', Object.assign({ by: S.by }, sc)),
        get('weekdays', { dim: sc.dim, val: sc.val }).catch(() => null),   // не ответил — без этого блока, остальное показываем
      ]);
      if (seq !== S.seq) return;
      S.ov = ov; S.bd = bd; S.week = week;
      if (METRICS[S.metric] == null) S.metric = 'rub';
      renderTiles(); renderChart(); renderBreakdown();
      await loadList(false);
    } catch (err) {
      if (seq === S.seq) setSync('err', 'Не получилось загрузить данные — пробую ещё раз');
    } finally {
      if (seq === S.seq) for (const id of ['tiles', 'chartCard', 'weekCard', 'breakCard', 'listCard']) $(id).classList.remove('loadingfade');
    }
  }

  // Gram-бот и Steam-бот грузятся отдельно от бота звёзд: говорим, если кто-то из них отстал.
  function botsNote(bots) {
    const list = Object.entries(bots || {});
    const names = (items) => items.map(([key]) => dimLabel('bot', key)).join(', ');
    const failed = list.filter(([, bot]) => bot.state === 'error');
    if (failed.length) return { kind: 'warn', text: names(failed) + ': нет свежих данных', hint: failed.map(([, bot]) => bot.error).join(' ') };
    const loading = list.filter(([, bot]) => bot.state === 'loading' || bot.state === 'wait');
    if (!loading.length) return null;
    const percent = Math.round(100 * loading.reduce((sum, [, bot]) => sum + (bot.progress || 0), 0) / loading.length);
    return { kind: 'ok', text: 'Догружаю историю: ' + names(loading) + ' · ' + percent + '%',
      hint: 'Продажи этих ботов появятся в цифрах, когда история загрузится. Бот звёзд уже считается.' };
  }

  function setSync(kind, text, hint) {
    $('sync').className = 'sync ' + kind;
    $('sync').title = hint || '';
    $('syncText').textContent = text;
  }

  function applyLive(live) {
    const sync = live.sync;
    if (!sync.ready) {
      $('app').hidden = true;
      $('loading').hidden = false;
      const percent = Math.round(sync.progress * 100);
      $('loadingMeter').hidden = false;
      $('loadingHint').hidden = false;
      $('loadingBar').style.width = percent + '%';
      $('loadingMeter').setAttribute('aria-valuenow', String(percent));
      $('loadingText').textContent = sync.error ? sync.error
        : 'Загружаю историю оплат из бота: ' + percent + '%' + (sync.step ? ' · ' + sync.step : '');
      return;
    }
    $('loading').hidden = true;
    if ($('app').hidden) { $('app').hidden = false; playEnter(); }
    const dayChanged = S.now && S.now.slice(0, 10) !== live.now.slice(0, 10);
    S.now = live.now; S.first = live.first; S.live = live;
    // Страницу только что открыли или к ней вернулись: пропущенные оплаты покажет catchUp, а не лента.
    const back = S.away && !document.hidden && !S.catching;
    const mark = back ? loadMark(live.now) : null;
    const unseen = !!mark && !reduceMotion.matches && live.feed.some((o) => Replay.isUnseen(mark, o));
    if (back) S.away = false;
    // Счётчик дня ждёт: в фоне — возвращения на страницу, а после него — прилёта пропущенных оплат.
    if (unseen || document.hidden) S.hold = true;
    else if (back) S.hold = false;
    renderHero(live);
    renderFeed(live.feed, back);
    Wallet.render($('wallet'), live.wallet);
    projectComets(live.projects, live.today.rub);
    if (unseen) catchUp(live, mark);
    else if (!document.hidden && !S.catching) saveMark(live.feed);   // пока летят пропущенные, отметку двигает только endCatchUp
    if (sync.error) setSync('err', sync.error);
    else if (sync.age != null && sync.age > Math.max(180, sync.poll * 5)) setSync('err', 'Нет свежих данных уже ' + Math.round(sync.age / 60) + ' мин');
    else {
      const note = botsNote(sync.bots);
      if (note) setSync(note.kind, note.text, note.hint);
      else setSync('ok', 'Онлайн', 'Новые оплаты появляются сами, через пару секунд после выдачи.');
    }
    // Счётчик, лента и кометы живут от каждой оплаты; графики и списки ниже — не чаще раза в RELOAD_MS.
    if (dayChanged || (S.version !== sync.version && Date.now() - S.reloadAt > RELOAD_MS)) {
      S.version = sync.version;
      S.reloadAt = Date.now();
      reload();
    }
  }

  // Сервер держит запрос живого экрана, пока не придёт оплата (не дольше 10 секунд), — поэтому она видна сразу.
  const POLL_MS = 10000, NEXT_MS = 1000, RELOAD_MS = 30000, ANSWER_MS = 30000;
  let tickTimer = 0, ticking = false, waiting = null, liveMark = null;
  async function getLive() {
    const asked = liveMark, began = Date.now(), request = new AbortController();
    const limit = setTimeout(() => request.abort(), ANSWER_MS);   // связь пропала молча — спросим заново
    waiting = request;
    try {
      const live = await get('live', { mark: asked }, request.signal);
      liveMark = live.mark;
      // Ответил сразу и без новостей — сервер больше не держит запросы: спрашиваем редко.
      const held = live.mark !== asked || Date.now() - began > NEXT_MS;
      return { live, wait: held ? NEXT_MS : POLL_MS };
    } finally {
      clearTimeout(limit);
      waiting = null;
    }
  }
  async function tick() {
    clearTimeout(tickTimer);
    if (locked || ticking) return;
    ticking = true;
    let wait = POLL_MS;
    try {
      if (!S.sessionOk) await checkSession();
      if (!locked) {
        if (!S.metaOk) { S.meta = await get('meta'); S.metaOk = true; }
        const answer = await getLive(), live = answer.live;
        wait = answer.wait;
        applyLive(live);
        if (Date.now() - S.aiAt > AI_EVERY_MS) loadAI();
        if (Date.now() - S.projAt > PROJ_EVERY_MS) loadProjects();
        if (live.sync.ready && Date.now() - S.wbAt > WB_EVERY_MS) loadWinback();
        if (!live.sync.ready) wait = 3000;
      }
    } catch (err) {
      liveMark = null;
      if (!locked && !document.hidden) offline();             // свернули страницу — запрос прервали мы сами
    }
    ticking = false;
    // В фоне не опрашиваем: телефон не тратит батарею, а при возврате обновляемся сразу.
    if (!locked && !document.hidden) tickTimer = setTimeout(tick, wait);
  }

  // Раздел smartAIbot грузится сам по себе: его сбой не мешает живому экрану.
  async function loadAI() {
    S.aiAt = Date.now();
    try {
      const data = await get('ai');
      AI.show(data);
      S.aiOn = !!data.enabled;
      projectsTab();
    } catch (err) {
      S.aiAt = 0;                                              // попробуем со следующим обновлением
    }
  }

  // Вкладка «Проекты» видна, если есть хоть что-то: активность smartAIbot или оплаты проектов.
  function projectsTab() {
    const on = S.aiOn || S.projOn;
    $('tabbar').querySelector('[data-view="ai"]').hidden = !on;
    if (!on && document.body.dataset.view === 'ai') setView('now');
  }
  async function loadProjects() {
    S.projAt = Date.now();
    try {
      S.projOn = Projects.show(await get('projects'));
      projectsTab();
    } catch (err) {
      S.projAt = 0;
    }
  }

  // Возвраты — тоже сами по себе: раздел остаётся с прошлыми цифрами, если запрос не прошёл.
  async function loadWinback() {
    S.wbAt = Date.now();
    try {
      Winback.show(await get('winback'));
    } catch (err) {
      S.wbAt = 0;
    }
  }

  function offline() {
    if (S.now) { setSync('err', 'Нет связи с сервером статистики'); return; }
    $('app').hidden = true;
    $('loading').hidden = false;
    $('loadingMeter').hidden = true;
    $('loadingHint').hidden = true;
    $('loadingText').textContent = 'Нет связи с сервером статистики. Пробую ещё раз…';
  }

  // ---------- вход ----------
  let locked = false;
  let linkError = '';                                        // ссылка партнёра не подошла — скажем на экране входа
  function showLogin() {
    if (locked) return;
    locked = true;
    clearTimeout(tickTimer);
    hideTip();
    for (const id of ['app', 'loading', 'drawer', 'scrim']) $(id).hidden = true;
    if ($('partners').open) $('partners').close();
    $('loginError').textContent = linkError;
    $('loginError').hidden = !linkError;
    $('login').hidden = false;
    $('loginPass').focus();
  }

  // Партнёр открыл личную ссылку: входим по ней, а код сразу убираем из адреса.
  async function enterByLink() {
    const code = Partners.codeFrom(location.hash);
    if (!code) return;
    history.replaceState(history.state, '', location.pathname + location.search);
    const result = await Partners.redeem(code);
    linkError = result.ok ? '' : result.error;
  }

  $('loginForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const error = $('loginError'), button = $('loginBtn');
    button.disabled = true;
    error.hidden = true;
    try {
      const typed = $('loginPass').value;
      const code = Partners.codeFrom(typed);                 // партнёр вставил свою ссылку вместо пароля
      const resp = await fetch(code ? 'api/invite' : 'api/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(code ? { code } : { password: typed }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok) {
        $('loginPass').value = '';
        $('login').hidden = true;
        locked = false;
        linkError = '';
        S.sessionOk = false;                                 // перечитать, кто вошёл: владелец или партнёр
        tick();
        return;
      }
      error.textContent = data.error || 'Не получилось войти';
    } catch (err) {
      error.textContent = 'Нет связи с сервером статистики';
    } finally {
      button.disabled = false;
    }
    error.hidden = false;
    $('loginPass').select();
  });

  $('logout').addEventListener('click', async () => {
    await fetch('api/logout', { method: 'POST' }).catch(() => {});
    location.reload();
  });

  // Нужен ли пароль и введён ли он. Без сети — ошибка: tick покажет «нет связи» и спросит снова.
  async function checkSession() {
    const resp = await fetch('api/session', { headers: { Accept: 'application/json' } });
    const session = await resp.json();
    S.sessionOk = true;
    $('logout').hidden = !session.auth;
    Partners.show(session);
    Widget.show(session);
    if (!session.ok) showLogin();
  }

  // ---------- установка на экран телефона ----------
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const remembered = (key) => { try { return localStorage.getItem(key); } catch (err) { return null; } };
  if (remembered(AGAINST_KEY) === 'week') S.against = 'week';
  let installEvent = null;
  function showInstall(text, withButton) {
    if (standalone || remembered('installHidden')) return;
    $('installText').textContent = text;
    $('installBtn').hidden = !withButton;
    $('install').hidden = false;
  }
  window.addEventListener('beforeinstallprompt', (ev) => {
    ev.preventDefault();
    installEvent = ev;
    showInstall('Поставьте статистику на экран телефона — будет открываться как приложение.', true);
  });
  window.addEventListener('appinstalled', () => { $('install').hidden = true; });
  $('installBtn').addEventListener('click', async () => {
    if (!installEvent) return;
    installEvent.prompt();
    await installEvent.userChoice.catch(() => {});
    installEvent = null;
    $('install').hidden = true;
  });
  $('installClose').addEventListener('click', () => {
    $('install').hidden = true;
    try { localStorage.setItem('installHidden', '1'); } catch (err) { /* без памяти — просто скрываем */ }
  });
  if (/iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)) {
    showInstall('Чтобы открывать как приложение: нажмите «Поделиться» и выберите «На экран „Домой“».', false);
  }

  // ---------- запуск ----------
  $('more').addEventListener('click', () => loadList(true));
  $('sortSel').addEventListener('change', (ev) => { S.sort = ev.target.value; S.dir = 'desc'; loadList(false); });
  for (const b of $('tabbar').querySelectorAll('button')) b.addEventListener('click', () => setView(b.dataset.view));
  let searchTimer = 0;
  $('search').addEventListener('input', (ev) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { S.q = ev.target.value.trim(); loadList(false); }, 250);
  });
  $('drawerClose').addEventListener('click', closeUser);
  $('scrim').addEventListener('click', closeUser);
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !$('drawer').hidden) closeUser(); });
  window.addEventListener('scroll', hideTip, { passive: true });
  let resizeTimer = 0;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (S.ov) renderChart(); }, 150);
  });
  phone.addEventListener('change', () => { if (S.ov) renderList(); });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) { tick(); return; }
    S.away = true;
    liveMark = null;                                          // вернутся — ответ нужен сразу
    if (waiting) waiting.abort();
  });

  window.addEventListener('popstate', (ev) => {
    const state = ev.state || {};
    if (!$('drawer').hidden && !state.drawer) hideUser();
    const trail = S.pending || state.trail || S.trail.slice(0, 1);
    S.pending = null;
    if (JSON.stringify(trail) !== JSON.stringify(S.trail)) { S.trail = trail; S.grain = 'auto'; reload(); }
  });
  if (history.state) history.replaceState(null, '');   // страницу перезагрузили с открытой карточкой

  Sound.mount($('soundBtn'));
  // Полоска света внизу вспыхивает, когда комета долетает (вместе со звоном) — даже если звук выключен.
  const glow = $('glowLine');
  function flashGlow() {
    glow.classList.remove('flash');
    void glow.offsetWidth;                                   // перезапуск вспышки, если оплаты идут подряд
    glow.classList.add('flash');
  }
  const wallSound = {
    coin: (text) => { flashGlow(); Sound.coin(text); },
    fanfare: () => { flashGlow(); Sound.fanfare(); },
  };
  // Нажатие на глобус — «звездопад за день» (кнопка спрятана, но остаётся для клавиатуры).
  Wall.mount({ space: $('space'), slot: $('globeSlot'), party: $('party'), milestone: $('milestone'), sound: wallSound,
    onTap: () => $('replayBtn').click() });
  Replay.mount({
    button: $('replayBtn'), icon: $('replayIco'), text: $('replayText'), label: $('heroLabel'), sub: $('today'), hero: $('heroNum'),
    status: $('replayStatus'), load: () => get('replay'), shoot: Wall.shoot, odometer: Wall.odometer,
    restore: () => { if (S.live && !document.hidden) renderHero(S.live); },   // в фоне счётчик не трогаем: вернутся — дорастёт на глазах
  });
  Winback.mount({ card: $('wbCard'), asOf: $('wbAsOf'), note: $('wbNote'), total: $('wbTotal'), groups: $('wbGroups'),
    oneoff: $('wbOneoff'), send: $('wbSend'), progress: $('wbProgress'), journal: $('wbJournal') });
  window.BuddyCampaign.mount({ toast: $('wbToast'), reload: () => loadWinback() });   // решения по рассылкам — сразу видно
  // Нажатие на столбик под «вчера в это время»: звёзды — график бота звёзд, GPT и VPN — страница проекта.
  // На телефоне это вкладки нижнего меню; на компьютере все разделы на одной странице — прокручиваем к нужному.
  function goProject(kind) {
    const stars = kind === 'stars';
    if (isPhone()) setView(stars ? 'trend' : 'ai');
    if (!stars) Projects.open(kind === 'pro' ? 'pay' : kind);   // Pro — страница Buddy Pay
    if (!isPhone()) {
      const target = stars ? $('presets').closest('section') : $('projTop');
      target.scrollIntoView({ behavior: reduceMotion.matches ? 'auto' : 'smooth', block: 'start' });
    }
  }
  Projects.mount({ box: $('projects'), top: $('projTop'), pick: $('projPick'), periods: $('projPeriods'), aiCard: $('aiCard'),
    legend: $('wallProj'), load: (params) => get('project', params), go: goProject,
    person: (id, who) => openUser(id, who) });
  AI.mount({ card: $('aiCard'), tab: null, asOf: $('aiAsOf'), warn: $('aiWarn'),
    tiles: $('aiTiles'), legend: $('aiLegend'), quiet: $('aiQuiet') });
  // Долистали ленту почти до конца — подгружаем следующие оплаты за сегодня.
  if ('IntersectionObserver' in window) {
    // Полоска у самого низа (под нижним меню телефона) не в счёт — там строк всё равно не разглядеть.
    new IntersectionObserver((entries) => { feedInView = entries[entries.length - 1].isIntersecting; },
      { rootMargin: '0px 0px -100px 0px' }).observe($('feed'));
    new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) loadMoreToday(); },
      { rootMargin: '0px 0px ' + NEAR_END_PX + 'px 0px' }).observe($('feedMore'));
  }
  // На компьютере лента справа листается сама: долистали почти до конца — подгружаем следующие оплаты.
  const feedBox = $('feed').parentElement;
  feedBox.addEventListener('scroll', () => {
    if (stacked.matches) return;
    feedBox.classList.toggle('scrolled', feedBox.scrollTop > 4);   // прокрутили — верх ленты тоже мягко тает
    if (nearFeedEnd()) loadMoreToday();
  }, { passive: true });
  stacked.addEventListener('change', () => { showFeedMore(); if (S.live) renderFeed(S.live.feed, true); });
  showFeedMore();
  Partners.mount({
    dialog: $('partners'), open: $('partnersBtn'), close: $('partnersClose'), form: $('partnerForm'), name: $('partnerName'),
    add: $('partnerAdd'), error: $('partnerError'), invite: $('invite'), inviteFor: $('inviteFor'), inviteLink: $('inviteLink'),
    copy: $('inviteCopy'), share: $('inviteShare'), list: $('partnerList'), empty: $('partnerEmpty'),
  });
  Widget.mount({ dialog: $('widget'), open: $('widgetBtn'), close: $('widgetClose'), copy: $('widgetCopy'), error: $('widgetError'),
    phones: $('widgetPhones'), list: $('widgetList') });
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
  enterByLink().finally(tick);
})();
