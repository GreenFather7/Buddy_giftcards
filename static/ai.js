/* Раздел smartAIbot: активность другого проекта по сводному отчёту его статистики (адрес api/ai).
   В отчёте только суммы по дням и группы последних действий — личных данных нет. «Активных за день»
   за неделю складывать нельзя (один человек приходит в разные дни), поэтому плитки показывают среднее. */
(() => {
  'use strict';

  const SVGNS = 'http://www.w3.org/2000/svg';
  const NF = new Intl.NumberFormat('ru-RU');
  const STALE_SECONDS = 30 * 60;                 // отчёт старше — говорим, что данные не свежие
  const BARS = 28;                               // столбиков в плитке: четыре недели, последняя — ярче
  const MIN_BASE = 3;                            // «вчера к среднему» — если до вчерашнего дня есть хотя бы столько дней
  const BAR = { w: 8, gap: 3, h: 34 };
  // Подписи короткие: на телефоне плитка в полэкрана. Что цифра — среднее за день, сказано в шапке раздела.
  const METRICS = [
    { key: 'active', label: 'Активные', sub: 'человек в день' },
    { key: 'writers', label: 'Писали', sub: 'сообщения и медиа' },
    { key: 'requests', label: 'Запуски', sub: 'генераций в день' },
    { key: 'completed', label: 'Генерации', sub: 'готовых в день' },
  ];
  const STEPS = { other_action: 'Другое действие', message: 'Сообщение', command: 'Команда', menu: 'Меню', payment_screen: 'Экран оплаты' };

  const int = (n) => NF.format(Math.round(n || 0));
  const pct = (part, all) => (all > 0 ? Math.round((part || 0) / all * 1000) / 10 : 0);
  const pctText = (p) => String(p).replace('.', ',') + '%';
  const stepLabel = (step) => STEPS[step] || String(step).replace(/_/g, ' ');
  function plural(n, one, few, many) {
    const t = Math.abs(n) % 100, u = t % 10;
    if (t > 10 && t < 20) return many;
    return u === 1 ? one : u >= 2 && u <= 4 ? few : many;
  }

  /** '2026-12-07' → «пн, 7 дек.»; short — «7 дек.» (подписи под столбиками на узком экране) */
  function dayLabel(day, short) {
    const [y, m, d] = String(day).split('-').map(Number);
    const parts = short ? { day: 'numeric', month: 'short' } : { weekday: 'short', day: 'numeric', month: 'short' };
    return new Intl.DateTimeFormat('ru-RU', { ...parts, timeZone: 'UTC' }).format(Date.UTC(y, m - 1, d));
  }
  /** Время отчёта по часам проекта (у smartAIbot — Москва). */
  function clock(iso, zone) {
    const when = new Date(iso);
    if (Number.isNaN(when.getTime())) return '';
    const format = (tz) => new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit', timeZone: tz }).format(when);
    try { return format(zone || 'Europe/Moscow'); } catch (err) { return format('Europe/Moscow'); }
  }

  const mean = (list, key) => (list.length ? list.reduce((acc, day) => acc + (day[key] || 0), 0) / list.length : 0);
  const change = (now, before) => (before > 0 && now != null ? Math.round((now - before) / before * 100) : null);
  function shiftDay(day, by) {
    const [y, m, d] = String(day).split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d + by)).toISOString().slice(0, 10);
  }

  /** Полные дни: накопленные статистикой и свежие из отчёта (его цифры главнее), без сегодняшнего. */
  function fullDays(report, past) {
    const byDay = new Map();
    for (const day of (past && past.days) || []) if (day.active != null) byDay.set(day.day, day);
    for (const day of report.daily || []) byDay.set(day.day, day);
    const today = report.today ? report.today.day : null;
    return [...byDay.values()].filter((day) => !today || day.day < today).sort((a, b) => (a.day < b.day ? -1 : 1));
  }

  /** Вчерашняя отметка «к этому часу», если она именно за вчера и к последнему отчёту сегодня. */
  function sameTime(report, past) {
    const same = past && past.same_time;
    if (!same || !report.today) return null;
    const today = report.today.day;
    return same.now.slice(0, 10) === today && same.at.slice(0, 10) === shiftDay(today, -1) ? same : null;
  }

  /** Затихшие: прирост за неделю, а пока недели нет — со вчера. */
  function quietTrend(report, past) {
    if (!report.today) return null;
    const known = new Map(((past && past.days) || []).filter((day) => day.quiet != null).map((day) => [day.day, day.quiet]));
    const now = (report.inactivity || {}).inactive_7d || 0;
    for (const [by, back] of [['week', -7], ['day', -1]]) {
      const then = known.get(shiftDay(report.today.day, back));
      if (then != null) return { by, diff: now - then };
    }
    return null;
  }

  /** Сводка для раздела. По каждому показателю: среднее за последние 7 полных дней и к прошлой неделе,
   *  вчера — к среднему за 7 дней до него, сегодня — ко вчера на это же время, столбики по дням.
   *  past — история, накопленная статистикой (api/ai → history); без неё сравнений просто нет. */
  function summary(report, past) {
    const days = fullDays(report, past);
    const week = days.slice(-7), before = days.slice(-14, -7), base = days.slice(-8, -1);
    const yesterday = days.length ? days[days.length - 1] : null;
    const same = sameTime(report, past);
    const shown = days.slice(-BARS);
    const quiet = report.inactivity || {};
    return {
      days: week.length,
      since: days.length ? days[0].day : null,
      first: shown.length ? shown[0].day : null,
      last: shown.length ? shown[shown.length - 1].day : null,
      done: pct(mean(week, 'completed'), mean(week, 'requests')),
      sameAt: same ? same.now.slice(11) : null,
      metrics: METRICS.map((m) => ({
        key: m.key, label: m.label, sub: m.sub, avg: mean(week, m.key),
        week: before.length === 7 ? change(mean(week, m.key), mean(before, m.key)) : null,
        yesterday: yesterday ? yesterday[m.key] : null,
        vsBase: yesterday && base.length >= MIN_BASE ? change(yesterday[m.key], mean(base, m.key)) : null,
        today: report.today ? report.today[m.key] : null,
        vsSame: same && report.today ? change(report.today[m.key], same[m.key]) : null,
        bars: shown.map((day, i) => ({ day: day.day, value: day[m.key] || 0, recent: i >= shown.length - 7 })),
      })),
      quiet: { people: quiet.inactive_7d || 0, of: quiet.observed_30d || 0, share: pct(quiet.inactive_7d, quiet.observed_30d),
        trend: quietTrend(report, past) },
      steps: (report.inactive_steps || []).map((s) => ({ step: s.step, label: stepLabel(s.step), people: s.people, share: pct(s.people, quiet.inactive_7d) })),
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
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
    return node;
  }

  function bars(metric) {
    const max = Math.max(1, ...metric.bars.map((b) => b.value));
    const width = Math.max(1, metric.bars.length * (BAR.w + BAR.gap) - BAR.gap);
    const said = metric.bars.map((b) => dayLabel(b.day) + ' — ' + int(b.value)).join('; ');
    const box = svg('svg', { class: 'ai-bars', viewBox: '0 0 ' + width + ' ' + BAR.h, preserveAspectRatio: 'none', role: 'img',
      'aria-label': metric.label + ' по дням: ' + said });
    metric.bars.forEach((b, i) => {
      const h = Math.max(2, b.value / max * BAR.h);
      const rect = svg('rect', { x: i * (BAR.w + BAR.gap), y: BAR.h - h, width: BAR.w, height: h, rx: 1.5, class: b.recent ? 'recent' : 'past' });
      const title = svg('title', {});
      title.textContent = dayLabel(b.day) + ' — ' + int(b.value);
      rect.append(title);
      box.append(rect);
    });
    return box;
  }

  /** «▲ 4%», «▼ 13%», «≈ 0%». Рост — зелёный, падение — красное; у затихших (worseUp) наоборот. */
  function delta(p, worseUp) {
    if (p == null) return el('span', 'ai-delta');
    const sign = p > 0 ? '▲\u202f' : p < 0 ? '▼\u202f' : '≈\u202f';     // узкий неразрывный пробел: строка уже
    const tone = p === 0 ? 'flat' : (p > 0) !== !!worseUp ? 'good' : 'bad';
    return el('span', 'ai-delta ' + tone, sign + Math.abs(p) + '%');
  }

  function compareRow(name, value, p) {
    const row = el('div', 'ai-row');
    row.append(el('span', 'ai-row-name', name), el('span', 'ai-row-num', value == null ? '—' : int(value)), delta(p));
    return row;
  }

  function tile(metric, sum) {
    const node = el('div', 'tile ai-tile');
    const value = el('span', 'ai-value');
    value.append(el('span', 'tile-value', int(metric.avg)), delta(metric.week));
    const axis = el('span', 'ai-axis');
    axis.append(el('span', null, sum.first ? dayLabel(sum.first, true) : ''), el('span', null, sum.last ? dayLabel(sum.last, true) : ''));
    const rows = el('div', 'ai-rows');
    rows.append(compareRow('Вчера', metric.yesterday, metric.vsBase), compareRow('Сегодня', metric.today, metric.vsSame));
    node.append(
      el('span', 'tile-label', metric.label), value,
      el('span', 'tile-sub', metric.key === 'completed' ? pctText(sum.done) + ' запусков' : metric.sub),
      bars(metric), axis, rows);
    return node;
  }

  /** Что с чем сравнивается и когда появятся сравнения, которым ещё не хватает истории. */
  function legendText(sum) {
    const first = sum.metrics[0];
    const parts = ['Стрелка у средней — к прошлой неделе. «Вчера» — к среднему за 7 дней до него. '
      + '«Сегодня» — ко вчера на это же время' + (sum.sameAt ? ' (к ' + sum.sameAt + ')' : '') + '.'];
    const waiting = [];
    if (first.week == null && sum.since) waiting.push('с прошлой неделей — с ' + dayLabel(shiftDay(sum.since, 14), true));
    if (first.vsSame == null) waiting.push('«сегодня ко вчера» — со следующего дня');
    if (waiting.length && sum.since) parts.push('История копится с ' + dayLabel(sum.since, true) + ': сравнение ' + waiting.join(', ') + '.');
    return parts.join(' ');
  }

  function quietBlock(sum) {
    const box = el('div', 'ai-quiet-in');
    const head = el('div', 'ai-quiet-head');
    head.append(el('h3', null, 'Затихли'), el('span', 'ai-quiet-num', int(sum.quiet.people) + ' из ' + int(sum.quiet.of)));
    const meter = el('div', 'track ai-meter');
    const fill = el('i');
    fill.style.width = Math.min(100, sum.quiet.share) + '%';
    meter.append(fill);
    box.append(head, meter,
      el('p', 'muted', pctText(sum.quiet.share) + ' тех, кого видели за 30 дней, ничего не делали последние 7 дней.'));
    const trend = sum.quiet.trend;
    if (trend) {
      const line = el('p', 'ai-trend', trend.by === 'week' ? 'За неделю: ' : 'Со вчера: ');
      const tone = trend.diff > 0 ? 'bad' : trend.diff < 0 ? 'good' : 'flat';
      line.append(el('span', 'ai-delta ' + tone, (trend.diff > 0 ? '+' : trend.diff < 0 ? '−' : '') + int(Math.abs(trend.diff))
        + ' ' + plural(Math.abs(trend.diff), 'человек', 'человека', 'человек')));
      box.append(line);
    }

    const steps = el('div', 'ai-steps');
    steps.append(el('h3', null, 'Последнее действие перед паузой'));
    const max = Math.max(1, ...sum.steps.map((s) => s.people));
    for (const s of sum.steps) {
      const row = el('div', 'ai-step');
      const track = el('div', 'track');
      const bar = el('i');
      bar.style.width = (s.people / max * 100).toFixed(1) + '%';
      track.append(bar);
      row.append(el('span', 'ai-step-name', s.label), track, el('span', 'ai-step-num', int(s.people) + ' · ' + pctText(s.share)));
      steps.append(row);
    }
    steps.append(el('p', 'muted', 'Это последнее, что человек сделал, а не причина, по которой он ушёл.'));
    return [box, steps];
  }

  // ---------- раздел на странице ----------
  let ui = null, shown = '';

  /** @param {{card: HTMLElement, tab: ?HTMLElement, asOf: HTMLElement, warn: HTMLElement, tiles: HTMLElement,
   *           legend: HTMLElement, quiet: HTMLElement}} nodes */
  function mount(nodes) { ui = nodes; }

  /** Ответ api/ai: {enabled, state, error, age, report}. Без ключа раздел и кнопка в меню скрыты. */
  function show(data) {
    if (!ui) return;
    const on = !!(data && data.enabled);
    ui.card.hidden = !on;
    if (ui.tab) ui.tab.hidden = !on;
    if (!on) return;
    const report = data.report;
    const stale = report && (data.age == null || data.age > STALE_SECONDS);
    ui.warn.hidden = !(data.error || stale);
    ui.warn.textContent = data.error ? 'Нет свежих данных: ' + data.error : 'Отчёт не обновлялся больше 30 минут';
    const key = JSON.stringify([report, data.history]);
    if (key === shown) return;                                 // те же цифры — ничего не перерисовываем
    shown = key;
    if (!report) {
      ui.asOf.textContent = 'Отчёт ещё не получен';
      ui.tiles.replaceChildren();
      ui.legend.textContent = '';
      ui.quiet.replaceChildren();
      return;
    }
    const at = clock(report.as_of, report.time_zone);
    const sum = summary(report, data.history);
    const zone = report.time_zone === 'Europe/Moscow' ? ' МСК' : '';
    ui.asOf.textContent = 'Данные на ' + at + zone + ' · в среднем за день, ' + sum.days + ' полных дней';
    ui.tiles.replaceChildren(...sum.metrics.map((metric) => tile(metric, sum)));
    ui.legend.textContent = legendText(sum);
    ui.quiet.replaceChildren(...quietBlock(sum));
  }

  window.BuddyAI = { mount, show, summary, dayLabel, clock, stepLabel };
})();
