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

  // ---------- Buddy Pay: PRO в музыкальных ботах ----------
  const PROJECT_NAMES = { stars: 'Звёзды', gpt: 'GPT', steam: 'Steam' };
  const PAY_STALE_S = 20 * 60;

  /** Сводка Buddy Pay: сегодня по его часам, звёзды по дням (считает сервер), итоги за 30 дней. */
  function paySummary(pb) {
    const st = pb.stats || {};
    const days = Array.isArray(st.by_day) ? st.by_day : [];
    const today = days[days.length - 1] || {};
    const yest = days[days.length - 2] || {};
    const stars = pb.stars_by_day || {};
    const sToday = stars[today.day] || { payments: 0, stars: 0 };
    const sYest = stars[yest.day] || { payments: 0, stars: 0 };
    const got = st.pro_granted || {}, lost = st.pro_removed || {}, made = st.bots_created || {}, clicks = st.start_clicks || {};
    const forBot = got.for_bot || {}, paid = got.stars || {}, deleted = lost.bot_deleted || {};
    const base = [
      ['PRO за ботов выдано', forBot.grants != null ? int(forBot.grants) + ' · ' + int(forBot.people) + ' чел.' : null],
      ['Снято — бот удалён', deleted.grants != null ? int(deleted.grants)
        + (deleted.avg_hours_after_grant != null ? ' · в среднем через ' + int(deleted.avg_hours_after_grant) + ' ч' : '') : null],
      ['Оплат звёздами', paid.payments != null ? int(paid.payments) + ' на ' + money(paid.stars, 'XTR') : null],
      ['Ботов живо сейчас', made.by_status_now && made.by_status_now.active != null ? int(made.by_status_now.active)
        + ' из ' + int(made.bots) : null],
      ['Переходов', clicks.clicks != null ? int(clicks.clicks) + ' · создали бота за сутки ' + int(clicks.people_created_bot_within_24h) : null],
    ].filter(([, v]) => v != null);
    return {
      sum: money(sToday.stars, 'XTR'),
      vs: 'оплат ' + int(sToday.payments) + ' · вчера за весь день ' + money(sYest.stars, 'XTR'),
      tiles: [
        ['Ботов создано', today.bots_created, 'вчера ' + int(yest.bots_created)],
        ['PRO за бота', today.bot_pro_granted, 'снято ' + int(today.bot_pro_revoked)],
        ['Переходов', today.start_clicks, 'вчера ' + int(yest.start_clicks)],
        ['С PRO за бота', st.people_with_active_bot_pro_now, 'человек сейчас'],
      ],
      base,
      bars: days.slice(-BARS).map((d) => ({ day: d.day, value: (stars[d.day] || {}).stars || 0, payments: (stars[d.day] || {}).payments || 0 })),
      projects: (Array.isArray(made.by_project) ? made.by_project : []).map((r) => [PROJECT_NAMES[r.project] || 'Без проекта',
        int(r.bots) + (r.deleted_by_now ? ' · удалено ' + int(r.deleted_by_now) : '')]),
      sources: (Array.isArray(made.by_source) ? made.by_source : []).slice(0, 5).map((r) => [r.source || 'без метки', int(r.bots)]),
      clock: typeof st.server_time === 'string' ? st.server_time.slice(11, 16) : '',
    };
  }

  function rows(cls, list) {
    const box = el('dl', cls);
    for (const [label, value] of list) {
      const row = el('div');
      row.append(el('dt', null, label), el('dd', null, value));
      box.append(row);
    }
    return box;
  }

  function payCard(pb) {
    const s = paySummary(pb);
    const node = el('article', 'card proj');
    const head = el('div', 'card-head wrap');
    const titles = el('div');
    titles.append(el('div', 'eyebrow', 'Проект'), el('h2', null, pb.name || 'Buddy Pay'));
    head.append(titles, el('p', 'muted proj-asof', s.clock ? 'Данные на ' + s.clock + ' по часам бота' : 'Подключаюсь…'));
    node.append(head);
    if (pb.error || (pb.age != null && pb.age > PAY_STALE_S)) {
      node.append(el('p', 'proj-warn', pb.error ? 'Нет свежих данных: ' + pb.error : 'Сводка давно не обновлялась'));
    }
    if (!pb.stats) return node;
    const hero = el('div', 'proj-hero');
    hero.append(el('div', 'proj-label', 'Сегодня · PRO за звёзды'), el('div', 'proj-sum', s.sum), el('div', 'proj-vs flat', s.vs));
    const tiles = el('dl', 'proj-tiles');
    for (const [label, value, sub] of s.tiles) {
      const t = el('div', 'proj-tile');
      t.append(el('dt', null, label), el('dd', null, value == null ? '—' : int(value)), el('dd', 'proj-sub', sub));
      tiles.append(t);
    }
    node.append(hero, tiles, chart(s.bars, 'XTR'), el('h3', null, 'За 30 дней'), rows('proj-base wide', s.base));
    if (s.projects.length) node.append(el('h3', null, 'Боты по проектам'), rows('proj-base', s.projects));
    if (s.sources.length) node.append(el('h3', null, 'Откуда создают ботов'), rows('proj-base', s.sources));
    node.append(el('p', 'muted proj-note', 'PRO включается во всех музыкальных ботах: за созданного бота (31 день) или за звёзды. '
      + 'Звёзды по дням — без админов и возвратов.'));
    return node;
  }

  // ---------- главный экран: кометы проектов и строка под глобусом ----------
  // На главном экране всё в рублях: звёзды Telegram (и «звёзды» VPN) — по курсу, который присылает сервер
  // (закупочная цена звезды в боте за 30 дней).
  const TAGS = { ai: 'GPT', vpn: 'VPN' };
  const STAR_CURRENCIES = ['XTR', 'VPN_UNITS'];
  const STAR_RUB_DEFAULT = 1.3;
  const SEEN_MAX = 200;

  /** Сумма в рублях: {'RUB': 1450, 'XTR': 90}, курс 1.31 → 1567.9. Незнакомые валюты не считаем. */
  const inRub = (amounts, rate) => Object.entries(amounts || {})
    .reduce((sum, [cur, v]) => sum + (cur === 'RUB' ? v : STAR_CURRENCIES.includes(cur) ? v * rate : 0), 0);
  const rateOf = (pulse) => (pulse && pulse.star_rub > 0 ? pulse.star_rub : STAR_RUB_DEFAULT);
  const rubText = (value) => int(value) + ' ₽';

  /** Подпись кометы в рублях: «+299 ₽ · GPT», оплата VPN звёздами — «+131 ₽ · VPN». */
  const cometText = (row, rate) => '+' + rubText(inRub({ [row.currency]: row.amount }, rate || STAR_RUB_DEFAULT))
    + ' · ' + (TAGS[row.product] || row.product);

  /** Какие оплаты проектов ещё не прилетали. seen — уже показанные (null: страницу только открыли —
   *  тогда всё, что есть, считаем показанным, без комет). Порядок — от ранней к поздней, как в ленте.
   *  @param {?Set<string>} seen @param {?{feed: Array}} pulse часть ответа api/live
   *  @returns {{seen: Set<string>, fresh: Array<{kind: string, text: string}>}} */
  function arrivals(seen, pulse) {
    const feed = (pulse && Array.isArray(pulse.feed) ? pulse.feed : []).filter((r) => TAGS[r.product] && r.amount > 0);
    const key = (r) => r.product + ':' + r.id, rate = rateOf(pulse);
    const fresh = seen ? feed.filter((r) => !seen.has(key(r))).reverse().map((r) => ({ kind: r.product, text: cometText(r, rate) })) : [];
    return { seen: new Set([...(seen || []), ...feed.map(key)].slice(-SEEN_MAX)), fresh };
  }

  /** Столбики под «вчера в это время»: чьи кометы каким цветом и сколько каждый собрал сегодня, в рублях.
   *  Оранжевые — бот звёзд (с ним Gram и Steam): это тот же большой счётчик вверху.
   *  @param {number} shopRub выручка бота звёзд за сегодня @returns {Array<{kind: string, name: string, sum: string}>} */
  function legend(pulse, shopRub) {
    const today = (pulse && pulse.today) || {}, rate = rateOf(pulse);
    return [{ kind: 'stars', name: 'Звёзды', sum: shopRub == null ? '—' : rubText(shopRub) }].concat(Object.keys(TAGS)
      .filter((p) => today[p]).map((p) => ({ kind: p, name: TAGS[p], sum: rubText(inRub(today[p], rate)) })));
  }

  let ui = null, shown = '', shownLegend = '';

  /** Столбики по проектам: сверху сумма, снизу точка цвета кометы и название. Без проектов (нет ключа) — скрыты. */
  function showLegend(pulse, shopRub) {
    const node = ui && ui.legend;
    if (!node) return;
    const items = pulse ? legend(pulse, shopRub) : [];
    const key = JSON.stringify(items);
    if (key === shownLegend) return;
    node.hidden = items.length < 2;
    node.replaceChildren(...items.map((it) => {
      const item = el('div', 'wp'), name = el('dt');
      item.dataset.kind = it.kind;
      name.append(el('i'), it.name);
      item.append(name, el('dd', null, it.sum));             // в разметке название первым, на экране сумма сверху (style.css)
      return item;
    }));
    shownLegend = key;
  }

  // ---------- раздел на странице ----------
  /** @param {{box: HTMLElement, legend: ?HTMLElement}} nodes */
  function mount(nodes) { ui = nodes; }

  /** Ответ api/projects: {enabled, projects: [...], paybot}. Возвращает, включён ли раздел. */
  function show(data) {
    if (!ui) return false;
    const list = data && data.enabled && Array.isArray(data.projects) ? data.projects : [];
    const pay = data && data.enabled ? data.paybot : null;
    const on = list.length > 0 || !!pay;
    ui.box.hidden = !on;
    if (!on) return false;
    const now = new Date();
    const key = JSON.stringify([list, pay]) + Math.floor(now.getTime() / 60000);   // раз в минуту — «вчера/сегодня» у времени
    if (key === shown) return true;
    ui.box.replaceChildren(...list.map((p) => card(p, now)), ...(pay ? [payCard(pay)] : []));
    shown = key;
    return true;
  }

  window.BuddyProjects = { mount, show, showLegend, summary, paySummary, amountsText, when, change, arrivals, legend, cometText, inRub };
})();
