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

  // ---------- Buddy Pay: PRO в музыкальных ботах ----------
  const PROJECT_NAMES = { stars: 'Звёзды', gpt: 'GPT', steam: 'Steam' };
  const PAY_STALE_S = 20 * 60;

  const pct = (part, whole) => (whole ? Math.round(part / whole * 100) + '%' : '—');
  const STATUS_ROWS = [['active', 'Живы сейчас'], ['waiting', 'Ждут установки (первые сутки)'], ['failed', 'Сбой установки']];

  /** Боты, которые люди создают ради PRO: сколько создали и удалили за 30 дней, по дням, когда удаляют,
   *  сколько ботов на человека. Всё — из сводки Buddy Pay (bots_created, bots_deleted, by_day). */
  function botsSummary(st, days) {
    const made = st.bots_created || {}, gone = st.bots_deleted || {}, now = made.by_status_now || {};
    if (made.bots == null) return null;
    const totals = [
      ['Создано', int(made.bots) + ' · ' + int(made.owners) + ' чел.'],
      ['Удалено из них', int(made.deleted_by_now) + ' · ' + pct(made.deleted_by_now, made.bots)],
    ].concat(STATUS_ROWS.filter(([key]) => now[key]).map(([key, label]) => [label, int(now[key])]));
    if (gone.bots != null) {
      totals.push(['Удалено за 30 дней', int(gone.bots) + (gone.had_pro != null ? ' · с PRO ' + int(gone.had_pro) : '')]);
    }
    if (gone.median_hours_after_create != null) {
      totals.push(['Удаляют обычно через', int(gone.median_hours_after_create) + ' ч после создания']);
    }
    return {
      totals,
      days: days.slice(-BARS).map((d) => ({ day: d.day, made: d.bots_created || 0, gone: d.bots_deleted || 0 })),
      when: (Array.isArray(gone.by_hours_after_create) ? gone.by_hours_after_create : []).filter((r) => r.bots)
        .map((r) => [r.hours + ' ч', int(r.bots) + ' · ' + pct(r.bots, gone.bots)]),
      perOwner: (Array.isArray(made.owners_by_bot_count) ? made.owners_by_bot_count : [])
        .map((r) => [int(r.bots) + ' ' + plural(r.bots, 'бот', 'бота', 'ботов'), int(r.owners) + ' чел.']),
    };
  }

  const WEEK = 7;
  /** «▲ +100%», «▼ −20%», «≈ так же» — неделя к прошлой. */
  function weekChange(now, before) {
    if (!before) return null;
    const r = Math.round((now - before) / before * 100);
    return r === 0 ? '≈ так же' : (r > 0 ? '▲ +' : '▼ −') + Math.abs(r) + '%';
  }
  const signed = (n) => (n > 0 ? '+' : n < 0 ? '−' : '±') + int(Math.abs(n));

  /** Общая динамика ботов людей — из нашей истории по дням (она длиннее 30 дней входа):
   *  живых на конец каждого дня, живых сейчас и за неделю, создано и удалено за 7 полных дней против прошлых 7.
   *  Сегодняшний день неполный — в сравнение недель не берём. Истории нет — null. */
  function botsTrend(st, history) {
    const list = (Array.isArray(history) ? history : []).filter((d) => d && typeof d.day === 'string' && d.alive != null);
    if (!list.length) return null;
    const today = typeof st.server_time === 'string' ? st.server_time.slice(0, 10) : '';
    const done = list[list.length - 1].day === today ? list.slice(0, -1) : list;
    const sum = (part, key) => part.reduce((a, d) => a + (d[key] || 0), 0);
    const week = done.slice(-WEEK), prev = done.length >= 2 * WEEK ? done.slice(-2 * WEEK, -WEEK) : null;
    const alive = list[list.length - 1].alive;
    const ago = list.length > WEEK ? list[list.length - 1 - WEEK].alive : null;
    const vs = (key) => {
      const now = sum(week, key);
      if (!prev) return int(now);
      const before = sum(prev, key), ch = weekChange(now, before);
      return int(now) + ' · было ' + int(before) + (ch ? ' · ' + ch : '');
    };
    return {
      alive,
      line: list.map((d) => ({ day: d.day, value: d.alive })),
      rows: [
        ['Не удалено сейчас', int(alive) + (ago != null ? ' · за неделю ' + signed(alive - ago) : '')],
        ['Создано за неделю', vs('created')],
        ['Удалено за неделю', vs('deleted')],
      ],
    };
  }

  /** Живых ботов на конец дня — линия с заливкой; последняя точка — сейчас. */
  function lineChart(points, label) {
    const box = el('div', 'proj-chart');
    if (points.length < 2) return box;
    const W = 300, H = 70, PAD = 3;
    const max = Math.max(1, ...points.map((p) => p.value));
    const x = (i) => (i / (points.length - 1)) * W;
    const y = (v) => H - PAD - (v / max) * (H - 2 * PAD);
    const line = points.map((p, i) => (i ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(p.value).toFixed(1)).join(' ');
    const pic = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, preserveAspectRatio: 'none', class: 'proj-line', role: 'img', 'aria-label': label });
    pic.append(svg('path', { d: line + ' L' + W + ' ' + H + ' L0 ' + H + ' Z', class: 'area' }), svg('path', { d: line, class: 'stroke' }));
    points.forEach((p, i) => {
      const hit = svg('rect', { x: x(i) - W / points.length / 2, y: 0, width: W / points.length, height: H, class: 'hit' });
      const title = svg('title');
      title.textContent = dayShort(p.day) + ': не удалено ' + int(p.value);
      hit.append(title);
      pic.append(hit);
    });
    const axis = el('div', 'proj-axis');
    axis.append(el('span', null, dayShort(points[0].day)), el('span', null, 'сейчас ' + int(points[points.length - 1].value)));
    box.append(pic, axis);
    return box;
  }

  /** Создано и удалено по дням: два столбика на день — создано (цвет проекта) и удалено (красный). */
  function pairChart(list) {
    const box = el('div', 'proj-chart');
    if (!list.length) return box;
    const max = Math.max(1, ...list.map((d) => Math.max(d.made, d.gone)));
    const half = BAR.w / 2;
    const width = list.length * (BAR.w + BAR.gap) - BAR.gap;
    const pic = svg('svg', { viewBox: '0 0 ' + width + ' ' + BAR.h, preserveAspectRatio: 'none', class: 'proj-bars pair', role: 'img',
      'aria-label': 'Ботов создано и удалено по дням за ' + list.length + ' дн.' });
    list.forEach((d, i) => {
      const x = i * (BAR.w + BAR.gap);
      [[d.made, 'made', 0], [d.gone, 'gone', half]].forEach(([value, cls, dx]) => {
        const h = Math.max(value ? 1 : 0, value / max * BAR.h);
        const rect = svg('rect', { x: x + dx, y: BAR.h - h, width: half, height: h, rx: 1, class: cls });
        const title = svg('title');
        title.textContent = dayShort(d.day) + ': создано ' + int(d.made) + ', удалено ' + int(d.gone);
        rect.append(title);
        pic.append(rect);
      });
    });
    const axis = el('div', 'proj-axis');
    axis.append(el('span', null, dayShort(list[0].day)), el('span', null, 'сегодня'));
    const legend = el('p', 'muted proj-legend');
    legend.append(el('span', 'proj-key made'), 'создано', el('span', 'proj-key gone'), 'удалено');
    box.append(pic, axis, legend);
    return box;
  }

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
      ['Переходов', clicks.clicks != null ? int(clicks.clicks) + ' · создали бота за сутки ' + int(clicks.people_created_bot_within_24h) : null],
    ].filter(([, v]) => v != null);
    return {
      sum: money(sToday.stars, 'XTR'),
      vs: 'оплат ' + int(sToday.payments) + ' · вчера за весь день ' + money(sYest.stars, 'XTR'),
      tiles: [
        ['Ботов создано', today.bots_created, 'вчера ' + int(yest.bots_created)],
        ['Ботов удалено', today.bots_deleted, 'вчера ' + int(yest.bots_deleted)],
        ['PRO за бота', today.bot_pro_granted, 'снято ' + int(today.bot_pro_revoked)],
        ['С PRO за бота', st.people_with_active_bot_pro_now, 'человек сейчас'],
      ],
      base,
      bots: botsSummary(st, days),
      trend: botsTrend(st, pb.bot_days),
      bars: days.slice(-BARS).map((d) => ({ day: d.day, value: (stars[d.day] || {}).stars || 0, payments: (stars[d.day] || {}).payments || 0 })),
      projects: (Array.isArray(made.by_project) ? made.by_project : []).map((r) => [PROJECT_NAMES[r.project] || 'Без проекта',
        int(r.bots) + (r.deleted_by_now ? ' · удалено ' + int(r.deleted_by_now) + ' (' + pct(r.deleted_by_now, r.bots) + ')' : '')]),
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
    node.append(hero, tiles);
    if (s.trend) {                       // динамика ботов — сразу под плитками, чтобы не искать её внизу страницы
      node.append(el('h3', null, 'Боты людей: сколько не удалено, по дням'),
        lineChart(s.trend.line, 'Не удалённых ботов людей по дням, за ' + s.trend.line.length + ' дн.'), rows('proj-base wide', s.trend.rows),
        el('p', 'muted proj-note', 'Неделя — 7 полных дней до вчера, «было» — 7 дней перед ними. Не удалено — работают, ждут установки или чинятся.'));
    }
    node.append(el('h3', null, 'Звёзды за PRO по дням'), chart(s.bars, 'XTR'), el('h3', null, 'За 30 дней'), rows('proj-base wide', s.base));
    if (s.bots) {
      node.append(el('h3', null, 'Боты людей: создано и удалено за 30 дней'), pairChart(s.bots.days),
        rows('proj-base wide', s.bots.totals));
      if (s.bots.when.length) node.append(el('h3', null, 'Когда удаляют после создания'), rows('proj-base', s.bots.when));
      if (s.bots.perOwner.length) node.append(el('h3', null, 'Сколько ботов у человека'), rows('proj-base', s.bots.perOwner));
    }
    if (s.projects.length) node.append(el('h3', null, 'Боты по проектам'), rows('proj-base', s.projects));
    if (s.sources.length) node.append(el('h3', null, 'Откуда создают ботов'), rows('proj-base', s.sources));
    node.append(el('p', 'muted proj-note', 'PRO включается во всех музыкальных ботах: за созданного бота (31 день) или за звёзды. '
      + 'Звёзды по дням — без админов и возвратов.'));
    return node;
  }

  // ---------- главный экран: кометы проектов и строка под глобусом ----------
  // На главном экране всё в рублях: звёзды Telegram (и «звёзды» VPN) — по курсу, который присылает сервер
  // (закупочная цена звезды в боте за 30 дней).
  const TAGS = { ai: 'GPT', vpn: 'VPN', pro: 'Pro' };      // pro — Buddy Pay: PRO в музыкальных ботах за звёзды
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

  let ui = null, shownLegend = '';

  /** Столбики по проектам на главном экране: сверху сумма, снизу точка цвета кометы и название.
   *  Нажатие открывает проект (звёзды — график бота звёзд). Без проектов (нет ключа) — скрыты. */
  function showLegend(pulse, shopRub) {
    const node = ui && ui.legend;
    if (!node) return;
    const items = pulse ? legend(pulse, shopRub) : [];
    const key = JSON.stringify(items);
    if (key === shownLegend) return;
    node.hidden = items.length < 2;
    node.replaceChildren(...items.map((it) => {
      const item = el('button', 'wp'), name = el('span', 'wp-name');
      item.type = 'button';
      item.dataset.kind = it.kind;
      item.setAttribute('aria-label', it.name + ': сегодня ' + it.sum + '. Открыть');
      name.append(el('i'), it.name);
      item.append(el('span', 'wp-sum', it.sum), name);
      item.addEventListener('click', () => { if (ui.go) ui.go(it.kind); });
      return item;
    }));
    shownLegend = key;
  }

  // ---------- вкладка «Проекты»: переключатель и страница выбранного проекта ----------
  const PICK_NAMES = { ai: 'GPT', vpn: 'VPN', pay: 'Buddy Pay' };
  const REFRESH_MS = 20000;                                 // страницу проекта на экране обновляем с той же частотой, что и сводку
  const PAGE_ROWS = 50;
  const ROWS_MAX = 500;
  let data = null, sel = null, period = 'today', rep = null, loadedAt = 0, loadingMore = false, shownPage = '';

  // Страница проекта на экране: на телефоне — открыта вкладка «Проекты», на компьютере раздел виден всегда.
  const visible = () => !!ui && !ui.box.hidden && ui.box.offsetParent !== null;

  function choices() {
    const on = data && data.enabled;
    const list = on && Array.isArray(data.projects) ? data.projects : [];
    return list.map((p) => [p.product, PICK_NAMES[p.product] || p.name]).concat(on && data.paybot ? [['pay', PICK_NAMES.pay]] : []);
  }

  function segButtons(host, options, current, onPick) {
    host.replaceChildren(...options.map(([key, label]) => {
      const b = el('button', null, label);
      b.type = 'button';
      b.setAttribute('aria-pressed', String(key === current));
      b.addEventListener('click', () => onPick(key));
      return b;
    }));
  }

  /** Свежесть и база выбранного проекта — из сводки api/projects. */
  function infoOf(product, now) {
    const p = ((data && data.projects) || []).find((x) => x.product === product);
    if (!p) return { asOf: null, error: null, stale: false, base: [] };
    const asOf = p.as_of ? new Date(p.as_of) : null;
    const ok = asOf && !Number.isNaN(asOf.getTime());
    return {
      asOf: ok ? new Intl.DateTimeFormat('ru-RU', { timeZone: 'Europe/Moscow', hour: '2-digit', minute: '2-digit' }).format(asOf) : null,
      error: p.error || null, stale: !!ok && now - asOf > STALE_MS, base: summary(p).base,
    };
  }

  function waiting(name) {
    const node = el('article', 'card proj');
    node.append(el('h2', null, name), el('p', 'muted', 'Загружаю…'));
    return node;
  }

  function render() {
    if (!ui) return;
    const opts = choices(), now = new Date();
    if (!opts.some(([key]) => key === sel)) sel = opts.length ? opts[0][0] : null;
    if (ui.pick) segButtons(ui.pick, opts, sel, (key) => open(key));
    if (ui.periods) {
      ui.periods.hidden = !sel || sel === 'pay';
      segButtons(ui.periods, window.BuddyProject.PERIODS, period, (key) => { period = key; render(); load(false); });
    }
    if (ui.aiCard) ui.aiCard.classList.toggle('off', sel !== 'ai');   // «Активность smartAIbot» — только на странице GPT
    const ready = rep && rep.product === sel && rep.period === period;
    const info = sel && sel !== 'pay' ? infoOf(sel, now) : null;
    const key = JSON.stringify([sel, period, sel === 'pay' ? data.paybot : ready ? rep : null, info, loadingMore])
      + Math.floor(now.getTime() / 60000);                  // раз в минуту — «вчера/сегодня» у времени оплат
    if (key === shownPage) return;
    shownPage = key;
    if (!sel) { ui.box.replaceChildren(); return; }
    if (sel === 'pay') { ui.box.replaceChildren(payCard(data.paybot)); return; }
    ui.box.replaceChildren(ready
      ? window.BuddyProject.page(rep, info, { more: () => load(true), loading: loadingMore, person: ui.person }, now)
      : waiting(PICK_NAMES[sel] || sel));
  }

  /** Загружает страницу проекта: первую (или столько, сколько уже долистали) либо следующую порцию оплат. */
  async function load(more) {
    if (!ui || !ui.load || !sel || sel === 'pay') return;
    const product = sel, per = period, same = rep && rep.product === product && rep.period === per;
    if (more && (!same || loadingMore)) return;
    const offset = more ? rep.rows.length : 0;
    const limit = more ? PAGE_ROWS : Math.min(ROWS_MAX, Math.max(PAGE_ROWS, same ? rep.rows.length : 0));
    if (more) { loadingMore = true; render(); }
    try {
      const got = await ui.load({ product, period: per, offset, limit });
      if (product !== sel || per !== period || !got || !got.enabled) return;
      if (more) {
        const have = new Set(rep.rows.map((r) => r.id));    // пока листали, пришли новые оплаты и сдвинули страницы
        rep = { ...got, rows: rep.rows.concat(got.rows.filter((r) => !have.has(r.id))) };
      } else {
        rep = got;
      }
      loadedAt = Date.now();
    } catch (err) {
      if (!more) loadedAt = 0;                              // попробуем со следующим обновлением
    } finally {
      if (more) loadingMore = false;
      render();
    }
  }

  /** Вкладку открыли или пришла свежая сводка: обновляем страницу проекта, если она на экране и давно не обновлялась. */
  function refresh() {
    if (visible() && sel && sel !== 'pay' && !loadingMore && Date.now() - loadedAt > REFRESH_MS - 1000) load(false);
  }

  /** Открыть проект: ai, vpn или pay (с главного экрана или переключателем). */
  function open(product) {
    if (product !== sel) { sel = product; loadedAt = 0; }
    render();
    refresh();
  }

  /** @param {{box: HTMLElement, top: ?HTMLElement, pick: ?HTMLElement, periods: ?HTMLElement, aiCard: ?HTMLElement,
   *           legend: ?HTMLElement, load: function(object): Promise<object>, go: function(string)}} nodes */
  function mount(nodes) { ui = nodes; }

  /** Ответ api/projects: {enabled, projects: [...], paybot}. Возвращает, включён ли раздел. */
  function show(next) {
    if (!ui) return false;
    data = next;
    const on = choices().length > 0;
    ui.box.hidden = !on;
    if (ui.top) ui.top.hidden = !on;
    if (!on) return false;
    render();
    refresh();
    return true;
  }

  window.BuddyProjects = { mount, show, open, refresh, showLegend, summary, paySummary, botsTrend, amountsText, change, arrivals,
    legend, cometText, inRub };
})();
