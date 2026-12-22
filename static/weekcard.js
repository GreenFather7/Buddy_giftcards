/* Блок «Дни недели» под графиком: сколько обычно приносит каждый день недели и все такие же дни подряд —
   «сегодня против всех вторников». Данные — api/weekdays (dashboard/weekdays.py), расчёт — в weekday.js,
   рисование — общими кирпичиками страницы (kit из app.js). */
(() => {
  'use strict';

  const W = window.BuddyWeekday;
  const SUMS = ['rub', 'profit', 'orders', 'buyers'];         // это известно по дням; остальное показываем выручкой
  const ORDER = [1, 2, 3, 4, 5, 6, 0];                         // неделя с понедельника
  const picked = { wd: null, span: 'near', drawn: null };     // null — сегодняшний день недели
  const $ = (id) => document.getElementById(id);

  /** Семь строк: день недели, полоска и обычная сумма; нажатие показывает все такие дни. */
  function rows(rep, metric, current, kit, again) {
    const { h } = kit, host = $('weekDays'), focused = host.contains(document.activeElement);
    const todayWd = W.number(rep.today);
    const list = ORDER.map((wd) => ({ wd, sum: W.summary(rep, wd, metric) }));
    const max = Math.max(1, ...list.map(({ sum }) => (sum && sum.usual) || 0));
    host.replaceChildren(...list.map(({ wd, sum }) => {
      const usual = sum ? sum.usual : null, fill = h('i');
      fill.style.width = Math.max(0, (usual || 0) / max * 100).toFixed(1) + '%';
      return h('button', { class: 'week-day', type: 'button', disabled: !sum, 'aria-pressed': String(wd === current),
        onclick: () => { picked.wd = wd === todayWd ? null : wd; again(); } },
      h('span', { class: 'week-name' }, W.TITLES[wd], wd === todayWd ? h('small', { text: 'сегодня' }) : null),
      h('span', { class: 'track' }, usual == null ? null : fill),
      h('span', { class: 'week-sum', text: usual == null ? 'мало данных' : kit.brief(usual, metric) }));
    }));
    if (focused) host.querySelector('[aria-pressed="true"]').focus();
  }

  /** «Сегодня к 10:49 — 51 615 ₽ ▲ +23% обычно по вторникам к этому часу 41 906 ₽». */
  function say(rep, sum, metric, kit) {
    const { h } = kit, full = kit.metrics[metric].full;
    const title = sum.isToday ? 'Сегодня к ' + rep.now.slice(11, 16) : W.last(sum.day) + ', ' + kit.dayMonth(sum.day);
    $('weekSay').replaceChildren(...[h('span', { text: title }), h('b', { text: full(sum.now) }),
      kit.deltaNode(kit.delta(sum.now, sum.before)),
      sum.before == null ? null : h('span', { class: 'muted',
        text: W.usually(sum.day) + (sum.isToday ? ' к этому часу ' : ' ') + full(sum.before) })].filter(Boolean));
    $('weekRank').textContent = W.rank(sum);
    $('weekLegend').replaceChildren(...(sum.usual == null ? [] : [h('i'), 'обычно за весь день ',
      h('b', { text: kit.brief(sum.usual, metric) })]));
  }

  function chart(rep, sum, metric, kit) {
    const { h } = kit, meta = kit.metrics[metric], clock = rep.now.slice(11, 16);
    const days = picked.span === 'all' ? sum.days : sum.days.slice(-(rep.weeks + (sum.isToday ? 1 : 0)));
    const isNow = (d) => d.k === rep.today;
    const key = [sum.day, picked.span, metric, days.length].join('|'), animate = key !== picked.drawn;
    picked.drawn = key;
    kit.drawBars($('weekChart'), days.map((d) => ({ value: d[metric], partial: isNow(d), axis: kit.dayMonth(d.k) })), {
      animate, height: 190, line: sum.usual, axis: meta.axis, whole: meta.whole, minLabel: 56,
      label: 'Все дни подряд: ' + W.many(sum.day), cap: (v) => kit.brief(v, metric),
      pick: (i) => kit.open(days[i].k),
      aria: (i) => kit.dayFull(days[i].k) + ': ' + meta.full(days[i][metric]),
      tip: (i) => {
        const d = days[i], now = isNow(d), base = now ? sum.before : sum.usual, value = d[metric];
        return [h('div', { class: 'tt-title', text: kit.dayFull(d.k) + (now ? ' · ещё идёт' : '') }),
          h('div', { class: 'tt-value', text: meta.full(value) }),
          base == null ? null : h('div', {}, kit.deltaNode(kit.delta(value, base)),
            h('span', { class: 'muted', text: ' к обычному дню' + (now ? ' в это время' : '') })),
          h('hr'),
          sum.isToday && !now ? kit.ttRow('К ' + clock + ' было', meta.full(d.same[metric])) : null,
          metric === 'rub' ? null : kit.ttRow('Выручка', kit.metrics.rub.full(d.rub)),
          metric === 'orders' ? null : kit.ttRow('Оплат', kit.metrics.orders.full(d.orders)),
          h('div', { class: 'tt-hint', text: 'Нажмите, чтобы открыть этот день' })].filter(Boolean);
      },
    });
  }

  /** @param {?object} rep ответ api/weekdays; нет данных — блока нет
   *  @param {string} metric что выбрано плиткой сверху
   *  @param {string} suffix фильтр в заголовке: « · Звёзды» */
  function render(rep, metric, suffix, kit) {
    const card = $('weekCard');
    card.hidden = !rep || !rep.days.length;
    if (card.hidden) return;
    const key = SUMS.includes(metric) ? metric : 'rub', again = () => render(rep, metric, suffix, kit);
    const current = picked.wd == null ? W.number(rep.today) : picked.wd;
    const sum = W.summary(rep, current, key) || W.summary(rep, W.number(rep.today), key);
    $('weekTitle').textContent = kit.metrics[key].label + ' по дням недели' + suffix;
    $('weekHint').textContent = 'Обычный день считаем по последним ' + rep.weeks + ' неделям, разовые всплески на него не влияют. '
      + 'Нажмите на день, чтобы увидеть все такие дни.';
    kit.seg($('weekSpan'), [['near', rep.weeks + ' недель'], ['all', 'Всё время']], picked.span,
      (span) => { picked.span = span; again(); });
    rows(rep, key, W.number(sum.day), kit, again);
    say(rep, sum, key, kit);
    chart(rep, sum, key, kit);
  }

  window.BuddyWeekCard = { render };
})();
