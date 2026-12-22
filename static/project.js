/* Страница проекта (smartAIbot или BuddyVPN) за период: выручка в рублях и с чем сравнить, плитки, столбики
   по часам, дням или неделям, активность по дням, база пользователей и все оплаты периода (данные — api/project).
   Звёзды Telegram и «звёзды» VPN пересчитаны в рубли на сервере по закупочной цене звезды. */
(() => {
  'use strict';

  const SVGNS = 'http://www.w3.org/2000/svg';
  const NF = new Intl.NumberFormat('ru-RU');
  const int = (n) => NF.format(Math.round(n || 0));
  const rub = (n) => int(n) + ' ₽';
  const SIGNS = { RUB: '₽', XTR: '⭐', VPN_UNITS: '⭐' };
  const STARS = ['XTR', 'VPN_UNITS'];
  const money = (value, cur) => int(value) + ' ' + (SIGNS[cur] || cur);
  const MSK = 'Europe/Moscow';
  const CHART = { h: 96, gap: 3 };

  const PERIODS = [['today', 'Сегодня'], ['yesterday', 'Вчера'], ['7d', '7 дней'], ['30d', '30 дней'], ['90d', '90 дней']];
  const TITLES = { today: 'Сегодня', yesterday: 'Вчера', '7d': 'За 7 дней', '30d': 'За 30 дней', '90d': 'За 90 дней' };
  // С чем сравниваем: [рост или падение, почти так же, раньше оплат не было].
  const VERSUS = {
    today: ['к вчера в это время', '≈ как вчера в это время', 'вчера в это время оплат не было'],
    yesterday: ['к позавчера', '≈ как позавчера', 'позавчера оплат не было'],
    '7d': ['к прошлым 7 дням', '≈ как в прошлые 7 дней', 'в прошлые 7 дней оплат не было'],
    '30d': ['к прошлым 30 дням', '≈ как в прошлые 30 дней', 'в прошлые 30 дней оплат не было'],
    '90d': ['к прошлым 90 дням', '≈ как в прошлые 90 дней', 'в прошлые 90 дней оплат не было'],
  };
  // Активность из сводок по дням: сумма за период или среднее за день; чего у проекта нет — не показываем.
  const ACTIVITY = [['registrations', 'Регистраций', 'sum'], ['active', 'Активны за день, в среднем', 'avg'],
    ['generations', 'Генераций', 'sum'], ['failed', 'Генераций с ошибкой', 'sum'], ['invited', 'Пришли по приглашению', 'sum'],
    ['subscriptions_created', 'Оформлено подписок', 'sum']];

  function plural(n, one, few, many) {
    const t = Math.abs(n) % 100, u = t % 10;
    if (t > 10 && t < 20) return many;
    return u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  }

  /** Изменение к прошлому такому же периоду; нет истории — null. */
  function versus(rep) {
    if (!rep.prev) return null;
    const now = rep.total.rub, before = rep.prev.rub, [to, same, none] = VERSUS[rep.period];
    if (!before) return now ? { dir: 'up', text: none } : null;
    const r = Math.round((now - before) / before * 100);
    if (r === 0) return { dir: 'flat', text: same };
    return { dir: r > 0 ? 'up' : 'down', text: (r > 0 ? '▲ +' : '▼ −') + Math.abs(r) + '% ' + to };
  }

  /** Один день — ещё и с тем же днём прошлой недели: сегодня — к этому же времени, вчера — целиком. Нет истории — null. */
  function weekly(rep) {
    if (!rep.week || !window.BuddyWeekday) return null;
    const W = window.BuddyWeekday, now = rep.total.rub, before = rep.week.rub, today = rep.period === 'today';
    const same = today ? ' в это время' : '';
    // «Прошлый понедельник» во вторник легко принять за вчера, поэтому для «вчера» — с датой.
    if (!before) return now ? { dir: 'up', text: (today ? W.at(rep.week.day) : 'неделей раньше') + same + ' оплат не было' } : null;
    const r = Math.round((now - before) / before * 100);
    if (r === 0) return { dir: 'flat', text: '≈ как ' + (today ? W.at(rep.week.day) : 'неделей раньше') + same };
    return { dir: r > 0 ? 'up' : 'down',
      text: (r > 0 ? '▲ +' : '▼ −') + Math.abs(r) + '% ' + (today ? W.to(rep.week.day) : W.toDate(rep.week.day)) + same };
  }

  /** Из чего сложилась сумма, если были звёзды: «12 300 ₽ + 900 ⭐ · звезда по 1,31 ₽». */
  function parts(total, rate) {
    const list = Object.entries(total.amounts || {}).filter(([, v]) => v > 0);
    if (!list.some(([cur]) => STARS.includes(cur))) return '';
    list.sort(([a], [b]) => (a === 'RUB' ? -1 : b === 'RUB' ? 1 : a < b ? -1 : 1));
    return list.map(([cur, v]) => money(v, cur)).join(' + ') + ' · звезда по '
      + new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(rate) + ' ₽';
  }

  const dayOf = (key) => {
    const [y, m, d] = String(key).split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d));
  };
  const dayShort = (key) => new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', timeZone: 'UTC' }).format(dayOf(key));

  /** Подпись столбика: «14:00–15:00», «16 дек.», «неделя с 14 дек.». */
  function bucketLabel(key, grain) {
    if (grain === 'hour') return String(key).padStart(2, '0') + ':00–' + String((Number(key) + 1) % 24).padStart(2, '0') + ':00';
    return grain === 'week' ? 'неделя с ' + dayShort(key) : dayShort(key);
  }

  /** Подписи под графиком слева и справа. @param {string} today сегодняшний день по Москве */
  function axis(rep, today) {
    const s = rep.series;
    if (!s.length) return ['', ''];
    if (rep.grain === 'hour') return ['00:00', '23:00'];
    const lastKey = s[s.length - 1].key;
    const last = rep.grain === 'week' ? (rep.last === today ? 'эта неделя' : 'с ' + dayShort(lastKey))
      : (lastKey === today ? 'сегодня' : dayShort(lastKey));
    return [(rep.grain === 'week' ? 'с ' : '') + dayShort(s[0].key), last];
  }

  /** Активность за период из сводок по дням. @returns {Array<[string, number]>} */
  function activity(days) {
    const list = Array.isArray(days) ? days : [];
    return ACTIVITY.map(([key, label, how]) => {
      const vals = list.map((d) => d[key]).filter((v) => typeof v === 'number');
      if (!vals.length) return null;
      const sum = vals.reduce((a, v) => a + v, 0);
      return [label, how === 'avg' ? Math.round(sum / vals.length) : sum];
    }).filter(Boolean);
  }

  /** '2026-12-16 08:14:32' (UTC) → «11:14», вчерашнее — «вчера 21:30», раньше — «14 дек. 09:00» (по Москве). */
  function when(paidAt, now) {
    const t = new Date(String(paidAt).replace(' ', 'T') + 'Z');
    if (Number.isNaN(t.getTime())) return '';
    const day = (d) => new Intl.DateTimeFormat('ru-RU', { timeZone: MSK, year: 'numeric', month: '2-digit', day: '2-digit' }).format(d);
    const clock = new Intl.DateTimeFormat('ru-RU', { timeZone: MSK, hour: '2-digit', minute: '2-digit' }).format(t);
    const ref = now || new Date();
    if (day(t) === day(ref)) return clock;
    if (day(t) === day(new Date(ref.getTime() - 86400000))) return 'вчера ' + clock;
    return new Intl.DateTimeFormat('ru-RU', { timeZone: MSK, day: 'numeric', month: 'short' }).format(t) + ' ' + clock;
  }
  const todayMsk = (now) => new Intl.DateTimeFormat('en-CA', { timeZone: MSK, year: 'numeric', month: '2-digit', day: '2-digit' }).format(now);
  const who = (row) => row.first_name || (row.username ? '@' + row.username : 'Без имени');
  const nth = (n) => (n === 1 ? 'первая покупка' : n ? n + '-я покупка' : '');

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

  /** Столбики выручки; нажатие (или наведение) на столбик пишет над графиком, что в нём. */
  function chart(rep, now) {
    const box = el('div', 'proj-chart big');
    const s = rep.series;
    const pick = el('p', 'proj-pick muted', 'Нажмите на столбик — покажу сумму');
    box.append(pick);
    if (!s.length) return box;
    const w = Math.max(4, Math.min(26, Math.floor(600 / s.length) - CHART.gap));
    const width = s.length * (w + CHART.gap) - CHART.gap, max = Math.max(1, ...s.map((b) => b.rub));
    const pic = svg('svg', { viewBox: '0 0 ' + width + ' ' + CHART.h, preserveAspectRatio: 'none', class: 'proj-bars tall',
      role: 'img', 'aria-label': 'Выручка: ' + TITLES[rep.period].toLowerCase() });
    const nowHour = Number(new Intl.DateTimeFormat('en-GB', { timeZone: MSK, hour: '2-digit', hourCycle: 'h23' }).format(now));
    const current = rep.grain === 'hour' ? (rep.period === 'today' ? nowHour : -1) : s.length - 1;
    const tell = (b) => {
      pick.textContent = bucketLabel(b.key, rep.grain) + ': ' + rub(b.rub) + ' · ' + int(b.payments) + ' '
        + plural(b.payments, 'оплата', 'оплаты', 'оплат');
    };
    s.forEach((b, i) => {
      const h = Math.max(b.rub > 0 ? 2 : 1, b.rub / max * CHART.h);
      const rect = svg('rect', { x: i * (w + CHART.gap), y: CHART.h - h, width: w, height: h, rx: 1.5,
        class: (i === current ? 'today' : '') + (b.rub > 0 ? '' : ' zero') });
      rect.addEventListener('click', () => tell(b));
      rect.addEventListener('mouseenter', () => tell(b));
      pic.append(rect);
    });
    const [left, right] = axis(rep, todayMsk(now));
    const ax = el('div', 'proj-axis');
    ax.append(el('span', null, left), el('span', null, right));
    box.append(pic, ax);
    return box;
  }

  function tiles(rep) {
    const t = rep.total, prev = rep.prev;
    const list = [
      ['Оплат', t.payments, prev ? 'было ' + int(prev.payments) : t.refunds ? 'возвратов ' + int(t.refunds) : ''],
      ['Платили', t.payers, plural(t.payers, 'человек', 'человека', 'человек')],
      ['Первых покупок', t.first, 'новые покупатели'],
      ['Средний чек', rub(t.avg), t.refunds ? 'возвратов ' + int(t.refunds) : 'в рублях'],
    ];
    const box = el('dl', 'proj-tiles');
    for (const [label, value, sub] of list) {
      const tile = el('div', 'proj-tile');
      tile.append(el('dt', null, label), el('dd', null, typeof value === 'number' ? int(value) : value), el('dd', 'proj-sub', sub));
      box.append(tile);
    }
    return box;
  }

  function rows(cls, list) {
    const box = el('dl', cls);
    for (const [label, value] of list) {
      const row = el('div');
      row.append(el('dt', null, label), el('dd', null, typeof value === 'number' ? int(value) : value));
      box.append(row);
    }
    return box;
  }

  /** Оплата в списке: сумма в рублях; если платили звёздами — сколько звёзд, строкой ниже.
   *  Нажатие открывает карточку покупателя — все его оплаты у нас. */
  function payment(row, rate, now, person) {
    const li = el('li', row.refunded ? 'refunded' : '');
    if (person && row.telegram_id) {
      const open = el('button', 'proj-row-open');
      open.type = 'button';
      open.setAttribute('aria-label', who(row) + ': ' + (row.title || 'покупка') + '. Открыть покупателя');
      open.addEventListener('click', () => person(row.telegram_id, row.first_name || row.username
        ? { name: row.first_name || '', username: row.username || '' } : null));
      li.classList.add('tap');
      li.append(open);
    }
    const stars = STARS.includes(row.currency);
    const inRub = row.amount == null ? null : row.currency === 'RUB' ? row.amount : stars ? row.amount * rate : null;
    const main = el('div', 'proj-last-main');
    main.append(el('span', 'proj-last-title', row.title || 'Покупка'),
      el('span', 'proj-last-sum', inRub == null ? (row.amount == null ? '—' : money(row.amount, row.currency)) : rub(inRub)));
    const sub = el('div', 'proj-last-sub');
    sub.append(el('span', null, when(row.paid_at, now)), el('span', 'proj-last-who', who(row)));
    if (stars) sub.append(el('span', null, money(row.amount, row.currency)));
    const tag = row.refunded ? 'возврат' : nth(row.purchase_no);
    if (tag) sub.append(el('span', row.purchase_no === 1 && !row.refunded ? 'proj-first' : 'proj-nth', tag));
    li.append(main, sub);
    return li;
  }

  // Кирпичики для блоков GPT (gptstats.js): рисуют так же, как остальная страница.
  const kit = { el, int, plural, when, who, dayShort, title: (period) => TITLES[period].toLowerCase() };

  /** Вся страница проекта.
   *  @param {object} rep ответ api/project (rows — все уже загруженные оплаты)
   *  @param {{asOf: ?string, error: ?string, stale: boolean, base: Array}} info из api/projects: свежесть и база
   *  @param {{more: function(), loading: boolean}} list «Показать ещё» */
  function page(rep, info, list, now) {
    const node = el('article', 'card proj project-page');
    const head = el('div', 'card-head wrap');
    const titles = el('div');
    titles.append(el('div', 'eyebrow', 'Проект'), el('h2', null, rep.name));
    head.append(titles, el('p', 'muted proj-asof', info.asOf ? 'Данные на ' + info.asOf + ' МСК' : 'Подключаюсь…'));
    node.append(head);
    if (info.error || info.stale) node.append(el('p', 'proj-warn', info.error ? 'Нет свежих данных: ' + info.error : 'Вход давно не отвечал — цифры могут отставать'));

    const hero = el('div', 'proj-hero');
    hero.append(el('div', 'proj-label', TITLES[rep.period]), el('div', 'proj-sum', rub(rep.total.rub)));
    const vs = versus(rep);
    if (vs) hero.append(el('div', 'proj-vs ' + vs.dir, vs.text));
    const wk = weekly(rep);
    if (wk) hero.append(el('div', 'proj-vs ' + wk.dir, wk.text));
    const mix = parts(rep.total, rep.rate);
    if (mix) hero.append(el('div', 'proj-mix muted', mix));
    node.append(hero, tiles(rep), chart(rep, now));

    const act = activity(rep.activity);
    if (act.length) node.append(el('h3', null, 'Активность · ' + TITLES[rep.period].toLowerCase()), rows('proj-base', act));
    if (window.BuddyGptStats) node.append(...window.BuddyGptStats.blocks(rep, kit, now, list.person));   // у GPT: лимиты, модели
    if (window.BuddyVpnActs) node.append(...window.BuddyVpnActs.blocks(rep, kit, now, list.person));     // у VPN: что делают
    if (info.base && info.base.length) node.append(el('h3', null, 'База сейчас'), rows('proj-base', info.base));

    node.append(el('h3', null, 'Оплаты · ' + int(rep.count)));
    const listNode = el('ol', 'proj-last');
    for (const row of rep.rows || []) listNode.append(payment(row, rep.rate, now, list.person));
    if (!listNode.children.length) listNode.append(el('li', 'proj-empty', 'Оплат за этот период нет'));
    node.append(listNode);
    if ((rep.rows || []).length < rep.count) {
      const more = el('button', 'btn proj-more', list.loading ? 'Загружаю…' : 'Показать ещё');
      more.type = 'button';
      more.disabled = !!list.loading;
      more.addEventListener('click', list.more);
      node.append(more);
    }
    if (rep.since) node.append(el('p', 'muted proj-note', 'История оплат — с ' + dayShort(rep.since) + ' '
      + dayOf(rep.since).getUTCFullYear() + '. Звёзды в рублях — по закупочной цене звезды в боте.'));
    return node;
  }

  window.BuddyProject = { PERIODS, page, versus, weekly, parts, axis, activity, bucketLabel, when };
})();
