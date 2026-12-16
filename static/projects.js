/* Вкладка «Проекты»: живые оплаты и сводки smartAIbot и BuddyVPN (адрес api/projects).
   Суммы — по валютам как есть: у smartAIbot рубли и звёзды, у VPN — звёзды по его учёту (это не рубли).
   Сегодня сравнивается со вчера к этому же времени. Имена покупателей — только текстом. */
(() => {
  'use strict';

  const SVGNS = 'http://www.w3.org/2000/svg';
  const NF = new Intl.NumberFormat('ru-RU');
  const int = (n) => NF.format(Math.round(n || 0));
  const SIGNS = { RUB: '₽', XTR: '⭐', VPN_UNITS: '⭐' };
  const MAIN = { ai: 'RUB', vpn: 'VPN_UNITS' };            // валюта для графика по дням
  const STALE_MS = 10 * 60 * 1000;                        // проверка входа старше — говорим, что данные не свежие
  const BARS = 30;
  const BAR = { w: 8, gap: 3, h: 46 };

  function plural(n, one, few, many) {
    const t = Math.abs(n) % 100, u = t % 10;
    if (t > 10 && t < 20) return many;
    return u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  }
  const money = (value, cur) => int(value) + ' ' + (SIGNS[cur] || cur);
  /** {'RUB': 639, 'XTR': 90} → «639 ₽ + 90 ⭐»; главная валюта первой. */
  function amountsText(amounts, main) {
    const list = Object.entries(amounts || {}).filter(([, v]) => v > 0)
      .sort(([a], [b]) => (a === main ? -1 : b === main ? 1 : a < b ? -1 : 1));
    return list.length ? list.map(([cur, v]) => money(v, cur)).join(' + ') : '0 ' + (SIGNS[main] || '');
  }
  function change(now, before) {
    if (!before) return now ? { dir: 'up', text: 'вчера в это время было 0' } : null;
    const r = Math.round((now - before) / before * 100);
    if (r === 0) return { dir: 'flat', text: '≈ как вчера в это время' };
    return { dir: r > 0 ? 'up' : 'down', text: (r > 0 ? '▲ +' : '▼ −') + Math.abs(r) + '% к вчера в это время' };
  }

  /** '2026-12-16 08:14:32' (UTC) → «11:14», вчерашнее — «вчера 21:30», раньше — «14 дек. 09:00» (по Москве). */
  function when(paidAt, now) {
    const t = new Date(String(paidAt).replace(' ', 'T') + 'Z');
    if (Number.isNaN(t.getTime())) return '';
    const day = (d) => new Intl.DateTimeFormat('ru-RU', { timeZone: 'Europe/Moscow', year: 'numeric', month: '2-digit', day: '2-digit' }).format(d);
    const clock = new Intl.DateTimeFormat('ru-RU', { timeZone: 'Europe/Moscow', hour: '2-digit', minute: '2-digit' }).format(t);
    const ref = now || new Date();
    if (day(t) === day(ref)) return clock;
    if (day(t) === day(new Date(ref.getTime() - 86400000))) return 'вчера ' + clock;
    return new Intl.DateTimeFormat('ru-RU', { timeZone: 'Europe/Moscow', day: 'numeric', month: 'short' }).format(t) + ' ' + clock;
  }
  const who = (row) => row.first_name || (row.username ? '@' + row.username : 'Без имени');
  const nth = (n) => (n === 1 ? 'первая покупка' : n ? n + '-я покупка' : '');

  /** Главные цифры проекта: сегодня, к вчера в это время, плитки и база. */
  function summary(p) {
    const main = MAIN[p.product] || 'RUB';
    const daily = p.daily || [];
    const today = daily.length ? daily[daily.length - 1] : {};
    const ov = p.overview || {};
    const subs = p.subscriptions || [];
    const paid = subs.filter((s) => !s.trial);
    const base = p.product === 'vpn'
      ? [['Пользователей', ov.users], ['Действует платных', ov.unexpired_paid_or_granted], ['Пробных сейчас', ov.unexpired_trials],
        ['Платных истекает за неделю', paid.length ? paid.reduce((a, s) => a + s.expiring_7d, 0) : null]]
      : [['Пользователей', ov.users], ['Активны за сутки', ov.active_24h], ['Активны за неделю', ov.active_7d], ['Платных тарифов', ov.active_plans]];
    return {
      main,
      sum: amountsText(p.today.amounts, main),
      delta: change((p.today.amounts || {})[main] || 0, (p.yesterday_same.amounts || {})[main] || 0),
      tiles: [
        ['Оплат', p.today.payments, 'вчера к этому часу ' + int(p.yesterday_same.payments)],
        ['Платили', p.today.payers, plural(p.today.payers, 'человек', 'человека', 'человек')],
        ['Первых покупок', p.today.first, 'новые покупатели'],
        ['Регистраций', today.day ? today.registrations : null, 'сегодня'],
      ],
      base: base.filter(([, v]) => v != null),
      bars: daily.slice(-BARS).map((d) => ({ day: d.day, value: (d.amounts || {})[main] || 0, payments: d.payments || 0 })),
    };
  }

  // ---------- рисование ----------
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function svg(tag, attrs) {
    const node = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    return node;
  }
  const dayShort = (day) => {
    const [y, m, d] = String(day).split('-').map(Number);
    return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'UTC' }).format(Date.UTC(y, m - 1, d));
  };

  function chart(bars, main) {
    const box = el('div', 'proj-chart');
    if (!bars.length) return box;
    const max = Math.max(1, ...bars.map((b) => b.value));
    const width = bars.length * (BAR.w + BAR.gap) - BAR.gap;
    const pic = svg('svg', { viewBox: '0 0 ' + width + ' ' + BAR.h, preserveAspectRatio: 'none', class: 'proj-bars', role: 'img',
      'aria-label': 'Выручка по дням за ' + bars.length + ' дн.' });
    bars.forEach((b, i) => {
      const h = Math.max(1, b.value / max * BAR.h);
      const rect = svg('rect', { x: i * (BAR.w + BAR.gap), y: BAR.h - h, width: BAR.w, height: h, rx: 1.5,
        class: i === bars.length - 1 ? 'today' : '' });
      const title = svg('title');
      title.textContent = dayShort(b.day) + ': ' + money(b.value, main) + ', ' + int(b.payments) + ' '
        + plural(b.payments, 'оплата', 'оплаты', 'оплат');
      rect.append(title);
      pic.append(rect);
    });
    const axis = el('div', 'proj-axis');
    axis.append(el('span', null, dayShort(bars[0].day)), el('span', null, 'сегодня'));
    box.append(pic, axis);
    return box;
  }

  function card(p, now) {
    const s = summary(p);
    const node = el('article', 'card proj');
    const head = el('div', 'card-head wrap');
    const titles = el('div');
    titles.append(el('div', 'eyebrow', 'Проект'), el('h2', null, p.name));
    const asOf = p.as_of ? new Date(p.as_of) : null;
    head.append(titles, el('p', 'muted proj-asof', asOf && !Number.isNaN(asOf.getTime())
      ? 'Данные на ' + new Intl.DateTimeFormat('ru-RU', { timeZone: 'Europe/Moscow', hour: '2-digit', minute: '2-digit' }).format(asOf) + ' МСК'
      : 'Подключаюсь…'));
    node.append(head);
    const stale = asOf && now - asOf > STALE_MS;
    if (p.error || stale) node.append(el('p', 'proj-warn', p.error ? 'Нет свежих данных: ' + p.error : 'Вход давно не отвечал — цифры могут отставать'));

    const hero = el('div', 'proj-hero');
    hero.append(el('div', 'proj-label', 'Сегодня'), el('div', 'proj-sum', s.sum));
    if (s.delta) hero.append(el('div', 'proj-vs ' + s.delta.dir, s.delta.text));
    node.append(hero);

    const tiles = el('dl', 'proj-tiles');
    for (const [label, value, sub] of s.tiles) {
      const t = el('div', 'proj-tile');
      t.append(el('dt', null, label), el('dd', null, value == null ? '—' : int(value)), el('dd', 'proj-sub', sub));
      tiles.append(t);
    }
    node.append(tiles, chart(s.bars, s.main));

    if (s.base.length) {
      const base = el('dl', 'proj-base');
      for (const [label, value] of s.base) {
        const row = el('div');
        row.append(el('dt', null, label), el('dd', null, int(value)));
        base.append(row);
      }
      node.append(base);
    }

    node.append(el('h3', null, 'Последние оплаты'));
    const list = el('ol', 'proj-last');
    for (const row of p.last || []) {
      const li = el('li', row.refunded ? 'refunded' : '');
      const main = el('div', 'proj-last-main');
      main.append(el('span', 'proj-last-title', row.title || 'Покупка'), el('span', 'proj-last-sum',
        row.amount == null ? '—' : money(row.amount, row.currency)));
      const sub = el('div', 'proj-last-sub');
      sub.append(el('span', null, when(row.paid_at, now)), el('span', 'proj-last-who', who(row)));
      const tag = row.refunded ? 'возврат' : nth(row.purchase_no);
      if (tag) sub.append(el('span', row.purchase_no === 1 && !row.refunded ? 'proj-first' : 'proj-nth', tag));
      li.append(main, sub);
      list.append(li);
    }
    if (!list.children.length) list.append(el('li', 'proj-empty', 'Оплат пока нет'));
    node.append(list);
    if (p.product === 'vpn') node.append(el('p', 'muted proj-note', 'Суммы VPN — в звёздах по его учёту, это не рубли от платёжной системы.'));
    return node;
  }

  // ---------- раздел на странице ----------
  let ui = null, shown = '';

  /** @param {{box: HTMLElement}} nodes */
  function mount(nodes) { ui = nodes; }

  /** Ответ api/projects: {enabled, projects: [...]}. Возвращает, включён ли раздел. */
  function show(data) {
    if (!ui) return false;
    const on = !!(data && data.enabled && Array.isArray(data.projects));
    ui.box.hidden = !on;
    if (!on) return false;
    const now = new Date();
    const key = JSON.stringify(data.projects) + Math.floor(now.getTime() / 60000);   // раз в минуту — «вчера/сегодня» у времени
    if (key === shown) return true;
    ui.box.replaceChildren(...data.projects.map((p) => card(p, now)));
    shown = key;
    return true;
  }

  window.BuddyProjects = { mount, show, summary, amountsText, when, change };
})();
